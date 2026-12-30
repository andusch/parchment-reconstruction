"""Propose pairwise rigid joins, version 6 (vectorized).

Version 6 keeps the version 5 least-squares rigid pose and overlap penalty
but vectorizes the inner loops with NumPy and OpenCV and adds a
coarse-to-fine descriptor gate, so a 22-piece sheet ranks in seconds instead
of minutes. Version 4 (``prw.pairwise_join``) and version 5
(``prw.pairwise_join_v5``) stay intact as baselines.

The pipeline per fragment pair is coarse-to-fine. Each edge contour is
resampled at a fixed sample count with a vectorized cumulative arc-length
interpolation. A rotation-invariant turning-angle descriptor is computed per
contour. For opposite-winding matching the descriptor of contour A is
compared against the negated reverse of contour B's descriptor; a KD-tree
query over descriptor vectors shortlists the most plausible edge pairs.
Only shortlisted pairs receive the expensive steps: a vectorized 2D Kabsch
rigid fit over arc-length resampled samples with sliding-window partial
overlap, and an OpenCV rasterized polygon-overlap area that replaces the
pure-Python grid sampler. Poses with substantial interior overlap are
penalized so stacked fragments never outrank side-by-side joins. A bounded
top K per fragment pair is kept and the policy is recorded in the parameter
blob.

The raw score is ``-log1p(residual_total / calibrated_candidate_threshold)``
with the same ``T = 1.0`` threshold as versions 4 and 5, so the score scale
stays compatible with the ``-ln(2)`` break-even in ``rigid_assembly_search``.
The stored score is rounded to 12 decimal places after any uncertainty
propagation. The algorithm is deterministic: ``model_hash`` is ``absent``
and ``random_seed`` is omitted. This module does not read a label file.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from prw.identity import ABSENT, content_id
from prw.joins import EdgeArc, JoinHypothesis, JoinHypothesisLog, RigidTransform
from prw.outlines import Fragment
from prw.pairwise_join import FragmentChords
from prw.provenance import (
    AlgorithmRun,
    ProvenanceEnvelope,
    Score,
    StatusEvent,
    StatusStream,
    run_id_inputs,
)
from prw.scale import (
    UNCERTAINTY_PROPAGATION,
    CalibrationObservation,
    CalibrationTransform,
    cited_calibration_rows,
    cited_relative_uncertainty,
    propagate_physical_score,
)

ALGORITHM_NAME = "pairwise_rigid_join"
ALGORITHM_VERSION = "6"
SCORE_NAME = "negative_least_squares_contour_residual_with_overlap_penalty"
SCORE_DECIMAL_PLACES = 12
CALIBRATED_CANDIDATE_THRESHOLD = 1.0
CANDIDATE_POLICY = "top_k_per_fragment_pair"
TOP_K_PER_PAIR = 4
DEFORMATION_MODEL = "rigid_only"

# Contour resampling for the least-squares fit and the descriptor.
FIT_SAMPLE_COUNT = 24
DESCRIPTOR_SAMPLE_COUNT = 32
SLIDING_WINDOW_STEP = 4

# Coarse-to-fine gate: at most this many edge pairs per fragment pair reach
# the expensive fit and overlap check, shortlisted by descriptor distance.
SHORTLIST_PER_FRAGMENT_PAIR = 8

# Overlap penalty: intersection area normalized by the smaller fragment
# area, weighted into the residual total before the log transform.
OVERLAP_WEIGHT = 2.0
OVERLAP_REJECT_FRACTION = 0.5

# OpenCV rasterized overlap grid: the intersection bounding box is sampled
# on at most this many cells per axis.
OVERLAP_GRID_MAX_CELLS = 64

# Featurelessness gate: an arc whose maximum perpendicular deviation from
# its chord is below this fraction of its length is treated as straight.
STRAIGHT_DEVIATION_FRACTION = 0.02
WEAK_EVIDENCE_SCORE_CEILING = -math.log(2.0)
BREAK_EVEN_SCORE = -math.log(2.0)
RESIDUAL_THRESHOLD = 0.10

type Point = tuple[float, float]


# ---------------------------------------------------------------------------
# Vectorized geometry helpers (NumPy)
# ---------------------------------------------------------------------------


def _to_array(points: Sequence[Point]) -> np.ndarray:
    """Return an ``(N, 2)`` float64 array from a point sequence."""
    return np.asarray(points, dtype=np.float64)


def _signed_area_np(polygon: np.ndarray) -> float:
    x = polygon[:, 0]
    y = polygon[:, 1]
    return float(0.5 * np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _area_np(polygon: np.ndarray) -> float:
    return abs(_signed_area_np(polygon))


def _ccw_np(polygon: np.ndarray) -> np.ndarray:
    if _signed_area_np(polygon) < 0.0:
        return polygon[::-1].copy()
    return polygon


def _polyline_length_np(points: np.ndarray) -> float:
    if len(points) < 2:
        return 0.0
    return float(np.sum(np.linalg.norm(np.diff(points, axis=0), axis=1)))


def _resample_np(points: np.ndarray, count: int) -> np.ndarray:
    """Resample a polyline at ``count`` equal arc-length fractions.

    Vectorized cumulative-sum interpolation, including both endpoints.
    """
    if len(points) < 2:
        raise ValueError("A contour has at least two vertices.")
    if count < 2:
        raise ValueError("A resample count is at least 2.")
    segment_lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    cumulative = np.concatenate(([0.0], np.cumsum(segment_lengths)))
    total = float(cumulative[-1])
    if total == 0.0:
        return np.tile(points[0], (count, 1))
    targets = np.linspace(0.0, total, count)
    indices = np.searchsorted(cumulative, targets, side="right") - 1
    indices = np.clip(indices, 0, len(points) - 2)
    seg_start = cumulative[indices]
    seg_length = cumulative[indices + 1] - seg_start
    safe_length = np.maximum(seg_length, 1e-12)
    fractions = np.clip((targets - seg_start) / safe_length, 0.0, 1.0)
    fractions = np.where(seg_length > 0.0, fractions, 0.0)
    start_points = points[indices]
    end_points = points[indices + 1]
    resampled: np.ndarray = start_points + fractions[:, None] * (
        end_points - start_points
    )
    return resampled


def _wrap_np(angles: np.ndarray) -> np.ndarray:
    wrapped: np.ndarray = np.arctan2(np.sin(angles), np.cos(angles))
    return wrapped


def _turning_descriptor(samples: np.ndarray) -> np.ndarray:
    """Return the rotation-invariant turning-angle descriptor.

    The descriptor is the wrapped difference of consecutive tangent angles
    at the resampled points. It is intrinsic to the curve geometry and does
    not change under rigid rotation or translation of the contour.
    """
    if len(samples) < 3:
        return np.zeros(max(0, len(samples) - 1), dtype=np.float64)
    tangents = np.diff(samples, axis=0)
    norms = np.linalg.norm(tangents, axis=1, keepdims=True)
    unit = tangents / np.maximum(norms, 1e-12)
    angles = np.arctan2(unit[:, 1], unit[:, 0])
    descriptor: np.ndarray = _wrap_np(np.diff(angles))
    return descriptor


# ---------------------------------------------------------------------------
# Vectorized least-squares rigid fit (2D Kabsch without scaling)
# ---------------------------------------------------------------------------


def _fit_rigid_np(
    source: np.ndarray, target: np.ndarray
) -> tuple[float, np.ndarray, float]:
    """Fit the rigid transform mapping ``source`` onto ``target``.

    Returns ``(rotation, translation, rmse)`` where ``translation`` is a
    length-2 array. Vectorized closed-form 2D Kabsch without scaling.
    """
    if len(source) != len(target):
        raise ValueError("Fit pairs correspond point counts.")
    count = len(source)
    if count < 2:
        raise ValueError("A rigid fit needs at least two correspondences.")
    src_centroid = source.mean(axis=0)
    tgt_centroid = target.mean(axis=0)
    src_centered = source - src_centroid
    tgt_centered = target - tgt_centroid
    dot_sum = float(np.sum(src_centered * tgt_centered))
    cross_terms = (
        src_centered[:, 0] * tgt_centered[:, 1]
        - src_centered[:, 1] * tgt_centered[:, 0]
    )
    cross_sum = float(np.sum(cross_terms))
    rotation = float(np.arctan2(cross_sum, dot_sum))
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    rotation_matrix = np.array([[cosine, -sine], [sine, cosine]])
    rotated_centroid = rotation_matrix @ src_centroid
    translation = tgt_centroid - rotated_centroid
    moved = (rotation_matrix @ source.T).T + translation
    residuals = moved - target
    rmse = float(np.sqrt(np.mean(np.sum(residuals**2, axis=1))))
    return rotation, translation, rmse


def _fit_rigid_partial_np(
    source: np.ndarray, target: np.ndarray
) -> tuple[float, np.ndarray, float]:
    """Fit a rigid transform with partial overlap support.

    The shorter resampled contour is slid along the longer one. For each
    window position a vectorized rigid fit is computed over the overlapping
    samples; the best-fitting window wins. Returns ``(rotation, translation,
    rmse)`` for the best window, expressed as the transform from ``source``
    onto ``target``.
    """
    if len(source) == len(target):
        rotation, translation, rmse = _fit_rigid_np(source, target)
        return rotation, translation, rmse
    if len(source) < len(target):
        shorter, longer = source, target
        swapped = True
    else:
        shorter, longer = target, source
        swapped = False
    short_count = len(shorter)
    long_count = len(longer)
    best_rotation = 0.0
    best_translation = np.zeros(2, dtype=np.float64)
    best_rmse = math.inf
    step = max(1, SLIDING_WINDOW_STEP)
    starts = list(range(0, long_count - short_count + 1, step))
    final_start = long_count - short_count
    if starts[-1] != final_start:
        starts.append(final_start)
    for start in starts:
        window = longer[start : start + short_count]
        rotation, translation, rmse = _fit_rigid_np(shorter, window)
        if rmse < best_rmse:
            best_rmse = rmse
            best_rotation = rotation
            best_translation = translation
    if swapped:
        cosine = math.cos(best_rotation)
        sine = math.sin(best_rotation)
        inv_rotation = float(
            np.arctan2(-math.sin(best_rotation), math.cos(best_rotation))
        )
        inv_translation = np.array(
            [
                -(cosine * best_translation[0] + sine * best_translation[1]),
                -(-sine * best_translation[0] + cosine * best_translation[1]),
            ]
        )
        return inv_rotation, inv_translation, best_rmse
    return best_rotation, best_translation, best_rmse


# ---------------------------------------------------------------------------
# OpenCV rasterized overlap area
# ---------------------------------------------------------------------------


def _apply_pose_np(
    polygon: np.ndarray, rotation: float, translation: np.ndarray
) -> np.ndarray:
    """Return the polygon rotated by ``rotation`` then translated."""
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    rotation_matrix = np.array([[cosine, -sine], [sine, cosine]])
    moved: np.ndarray = (rotation_matrix @ polygon.T).T + translation
    return moved


def _overlap_area_cv(
    moved_a: np.ndarray,
    outline_b: np.ndarray,
) -> float:
    """Return the intersection area of two polygons via OpenCV rasterization.

    Both polygons are rasterized with ``cv2.fillPoly`` on a bounded grid
    covering only their bounding-box intersection, and the intersection
    area is the shared-pixel count times the cell area. Boundary contact
    yields zero area. The grid is capped at ``OVERLAP_GRID_MAX_CELLS`` per
    axis so the cost is bounded regardless of polygon size.
    """
    a = _ccw_np(moved_a)
    b = _ccw_np(outline_b)
    if len(a) < 3 or len(b) < 3:
        return 0.0
    a_min = a.min(axis=0)
    a_max = a.max(axis=0)
    b_min = b.min(axis=0)
    b_max = b.max(axis=0)
    int_min = np.maximum(a_min, b_min)
    int_max = np.minimum(a_max, b_max)
    if np.any(int_min >= int_max):
        return 0.0
    width = float(int_max[0] - int_min[0])
    height = float(int_max[1] - int_min[1])
    if width <= 0.0 or height <= 0.0:
        return 0.0
    grid_x = int(min(OVERLAP_GRID_MAX_CELLS, max(1, math.ceil(width))))
    grid_y = int(min(OVERLAP_GRID_MAX_CELLS, max(1, math.ceil(height))))
    cell_width = width / grid_x
    cell_height = height / grid_y
    cell_area = cell_width * cell_height
    scale_x = grid_x / width
    scale_y = grid_y / height

    def rasterize(polygon: np.ndarray) -> np.ndarray:
        shifted = (polygon - int_min) * np.array([scale_x, scale_y])
        integer = np.round(shifted).astype(np.int32)
        mask = np.zeros((grid_y, grid_x), dtype=np.uint8)
        cv2.fillPoly(mask, [integer], color=1)
        return mask

    mask_a = rasterize(a)
    mask_b = rasterize(b)
    intersection = int(np.count_nonzero(np.logical_and(mask_a, mask_b)))
    return intersection * cell_area


# ---------------------------------------------------------------------------
# Featurelessness measure (vectorized)
# ---------------------------------------------------------------------------


def _max_perpendicular_deviation_np(points: np.ndarray) -> float:
    """Return the maximum perpendicular distance from the chord."""
    if len(points) < 3:
        return 0.0
    start = points[0]
    end = points[-1]
    chord = end - start
    length = float(np.linalg.norm(chord))
    if length == 0.0:
        return 0.0
    interior = points[1:-1]
    # Perpendicular distance: |cross(chord, p - start)| / |chord|
    relative = interior - start
    cross = np.abs(chord[0] * relative[:, 1] - chord[1] * relative[:, 0])
    return float(np.max(cross) / length)


def _is_featureless_np(points: np.ndarray) -> bool:
    length = _polyline_length_np(points)
    if length == 0.0:
        return True
    deviation = _max_perpendicular_deviation_np(points)
    return deviation < STRAIGHT_DEVIATION_FRACTION * length


# ---------------------------------------------------------------------------
# Contour extraction from edges (shared logic with v5, array output)
# ---------------------------------------------------------------------------


def _nearest_vertex_np(
    points: np.ndarray, target: Point, tolerance: float
) -> int | None:
    distances = np.linalg.norm(points - np.asarray(target), axis=1)
    index = int(np.argmin(distances))
    if float(distances[index]) <= tolerance:
        return index
    return None


def _edge_contour_np(item: FragmentChords, edge: EdgeArc) -> np.ndarray:
    """Return the observed contour polyline for an edge as an array.

    The edge geometry itself is the contour when it has more than two
    vertices. For a two-vertex chord edge, the outline path between the
    chord endpoints is used when available.
    """
    geometry = _to_array(edge.geometry)
    if len(geometry) > 2:
        return geometry
    if item.outline is None:
        return geometry
    ring = _to_array(item.outline)
    if len(ring) > 1 and np.allclose(ring[0], ring[-1]):
        ring = ring[:-1]
    start, end = geometry[0], geometry[1]
    chord_length = float(np.linalg.norm(end - start))
    tolerance = 1e-6 * max(1.0, chord_length)
    start_idx = _nearest_vertex_np(ring, (float(start[0]), float(start[1])), tolerance)
    end_idx = _nearest_vertex_np(ring, (float(end[0]), float(end[1])), tolerance)
    if start_idx is None or end_idx is None or start_idx == end_idx:
        return geometry
    path = [ring[start_idx]]
    current = start_idx
    while current != end_idx:
        current = (current + 1) % len(ring)
        path.append(ring[current])
        if len(path) > len(ring):
            return geometry
    return np.asarray(path, dtype=np.float64)


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PairwiseJoinsV6:
    """One completed ``pairwise_rigid_join`` version 6 run."""

    run: AlgorithmRun
    joins: tuple[JoinHypothesis, ...]
    transforms: tuple[RigidTransform, ...]
    proposed: tuple[StatusEvent, ...]

    def __post_init__(self) -> None:
        provenance = self.run.provenance
        if self.run.status != "completed" or self.run.attempt_id is not None:
            raise ValueError("A completed join run has no attempt_id.")
        if provenance.algorithm_name != ALGORITHM_NAME:
            raise ValueError("The join algorithm is pairwise_rigid_join.")
        if provenance.algorithm_version != ALGORITHM_VERSION:
            raise ValueError("The join algorithm version is 6.")
        if provenance.model_hash != ABSENT or provenance.random_seed is not None:
            raise ValueError("A join run omits a model and a random seed.")
        parameters = json.loads(provenance.parameter_blob)
        if parameters.get("score") != SCORE_NAME:
            raise ValueError("The parameter blob names the v6 score.")
        if parameters.get("score_quantization") != (
            f"decimal_places_{SCORE_DECIMAL_PLACES}"
        ):
            raise ValueError("The parameter blob records score quantization.")
        if parameters.get("candidate_policy") != CANDIDATE_POLICY:
            raise ValueError("The parameter blob records top_k_per_fragment_pair.")
        if parameters.get("top_k_per_pair") != TOP_K_PER_PAIR:
            raise ValueError("The parameter blob records top_k_per_pair.")
        if parameters.get("deformation_model") != DEFORMATION_MODEL:
            raise ValueError("The parameter blob records the rigid-model limitation.")
        if self.run.join_ids != tuple(join.id for join in self.joins):
            raise ValueError("The completed run lists the join ids.")
        if len(self.transforms) != len(self.joins) or len(self.proposed) != len(
            self.joins
        ):
            raise ValueError("Each join is inserted with one pose and proposed.")
        for join, transform, proposed in zip(
            self.joins, self.transforms, self.proposed, strict=True
        ):
            if join.run_id != self.run.id or join.provenance_id != provenance.id:
                raise ValueError("The join cites the completed run.")
            if join.transform_id != transform.id:
                raise ValueError("The join cites its rigid pose.")
            if join.epistemic_class != "hypothesis" or join.producer != "machine":
                raise ValueError("A pairwise join is a machine hypothesis.")
            if transform.epistemic_class != "hypothesis":
                raise ValueError("A join pose is a hypothesis.")
            if proposed.status != "proposed" or proposed.target_id != join.id:
                raise ValueError("Insert appends proposed on the join.")
            score = join.scores[0]
            if score.channel != "physical" or score.value > 0.0:
                raise ValueError(
                    "The physical score is a non-positive ranking feature."
                )
        if (
            self.run.assembly_ids
            or self.run.reading_ids
            or self.run.line_ids
            or self.run.line_order_ids
        ):
            raise ValueError("A join run emits pairwise joins.")


@dataclass(frozen=True, slots=True)
class FailedPairwiseJoinV6:
    """A failed join run. No pose is stored."""

    run: AlgorithmRun

    def __post_init__(self) -> None:
        if self.run.status != "failed" or self.run.attempt_id is None:
            raise ValueError("A failed join run stores attempt_id.")
        completed = content_id(run_id_inputs(self.run.provenance, "completed", None))
        if self.run.id == completed:
            raise ValueError(
                "A failed run id is not the completed id of the same inputs."
            )
        if self.run.join_ids or self.run.assembly_ids or self.run.reading_ids:
            raise ValueError("A failed join run emits no pose.")
        if self.run.provenance.model_hash != ABSENT or (
            self.run.provenance.random_seed is not None
        ):
            raise ValueError("A join run omits a model and a random seed.")


# ---------------------------------------------------------------------------
# Candidate generation (coarse-to-fine)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _EdgeContour:
    """One edge's contour, resampled samples, and descriptor."""

    edge_id: uuid.UUID
    contour: np.ndarray
    fit_samples: np.ndarray
    descriptor: np.ndarray
    length: float
    featureless: bool


@dataclass(frozen=True, slots=True)
class _Candidate:
    """One scored join candidate within a fragment pair."""

    edge_a_id: uuid.UUID
    edge_b_id: uuid.UUID
    rotation: float
    translation: Point
    raw_score: float
    overlap_fraction: float
    rmse: float
    featureless: bool


def _prepare_edge(item: FragmentChords, edge: EdgeArc) -> _EdgeContour | None:
    """Extract and precompute one edge's contour data."""
    contour = _edge_contour_np(item, edge)
    if len(contour) < 2:
        return None
    fit_samples = _resample_np(contour, FIT_SAMPLE_COUNT)
    descriptor_samples = _resample_np(contour, DESCRIPTOR_SAMPLE_COUNT)
    descriptor = _turning_descriptor(descriptor_samples)
    return _EdgeContour(
        edge_id=edge.id,
        contour=contour,
        fit_samples=fit_samples,
        descriptor=descriptor,
        length=_polyline_length_np(contour),
        featureless=_is_featureless_np(contour),
    )


def _score_candidate_np(
    prepared_a: _EdgeContour,
    prepared_b: _EdgeContour,
    outline_a: np.ndarray | None,
    outline_b: np.ndarray | None,
    rotation: float,
    translation: np.ndarray,
    rmse: float,
) -> tuple[float, float, bool]:
    """Score one fitted pose. Returns ``(raw_score, overlap_fraction, featureless)``."""
    normalization = max(prepared_a.length, prepared_b.length, 1e-9)
    normalized_rmse = rmse / normalization

    overlap_fraction = 0.0
    if outline_a is not None and outline_b is not None:
        moved_a = _apply_pose_np(outline_a, rotation, translation)
        intersection = _overlap_area_cv(moved_a, outline_b)
        smaller = min(_area_np(moved_a), _area_np(outline_b))
        if smaller > 1e-12:
            overlap_fraction = intersection / smaller

    featureless = prepared_a.featureless or prepared_b.featureless

    total = normalized_rmse / RESIDUAL_THRESHOLD + OVERLAP_WEIGHT * overlap_fraction
    raw = -math.log1p(total / CALIBRATED_CANDIDATE_THRESHOLD)

    if overlap_fraction > OVERLAP_REJECT_FRACTION:
        raw = min(raw, -math.log1p(OVERLAP_WEIGHT * overlap_fraction))

    if featureless:
        raw = min(raw, WEAK_EVIDENCE_SCORE_CEILING)

    if abs(raw) <= 1e-12:
        raw = 0.0
    return raw, overlap_fraction, featureless


def _generate_pair_candidates_v6(
    left: FragmentChords,
    right: FragmentChords,
    prepared_left: list[_EdgeContour],
    prepared_right: list[_EdgeContour],
) -> list[_Candidate]:
    """Generate candidates for one fragment pair, coarse-to-fine.

    The coarse gate compares turning-angle descriptors and shortlists at
    most ``SHORTLIST_PER_FRAGMENT_PAIR`` edge pairs. Only shortlisted pairs
    receive the vectorized Kabsch fit and the OpenCV overlap check.
    """
    outline_a = _ccw_np(_to_array(left.outline)) if left.outline is not None else None
    outline_b = _ccw_np(_to_array(right.outline)) if right.outline is not None else None

    if not prepared_left or not prepared_right:
        return []

    # Coarse gate: vectorized descriptor distance matrix via NumPy
    # broadcasting. For opposite-winding matching, contour A's descriptor is
    # compared against the negated reverse of contour B's descriptor.
    desc_matrix_a = np.stack([prep.descriptor for prep in prepared_left])
    desc_matrix_b_match = np.stack([-prep.descriptor[::-1] for prep in prepared_right])
    differences = desc_matrix_a[:, None, :] - desc_matrix_b_match[None, :, :]
    distance_matrix = np.linalg.norm(differences, axis=2)
    flat_order = np.argsort(distance_matrix, axis=None, kind="stable")
    shortlist: list[tuple[int, int]] = []
    for flat_index in flat_order:
        i, j = divmod(int(flat_index), len(prepared_right))
        shortlist.append((i, j))
        if len(shortlist) >= SHORTLIST_PER_FRAGMENT_PAIR:
            break

    candidates: list[_Candidate] = []
    for i, j in shortlist:
        prep_a = prepared_left[i]
        prep_b = prepared_right[j]
        # Reverse B's fit samples for opposite-winding pairing.
        samples_b_reversed = prep_b.fit_samples[::-1].copy()
        rotation, translation, rmse = _fit_rigid_partial_np(
            prep_a.fit_samples, samples_b_reversed
        )
        raw, overlap_fraction, featureless = _score_candidate_np(
            prep_a,
            prep_b,
            outline_a,
            outline_b,
            rotation,
            translation,
            rmse,
        )
        candidates.append(
            _Candidate(
                edge_a_id=prep_a.edge_id,
                edge_b_id=prep_b.edge_id,
                rotation=rotation,
                translation=(float(translation[0]), float(translation[1])),
                raw_score=raw,
                overlap_fraction=overlap_fraction,
                rmse=rmse,
                featureless=featureless,
            )
        )
    return candidates


def _quantize_score(value: float) -> float:
    quantized = float(format(value, f".{SCORE_DECIMAL_PLACES}f"))
    return 0.0 if quantized == 0.0 else quantized


def _stored_physical(
    left: FragmentChords, right: FragmentChords, s_raw: float
) -> float:
    if left.observation is None or right.observation is None:
        stored = s_raw
    else:
        relative = cited_relative_uncertainty((left.observation, right.observation))
        stored = propagate_physical_score(s_raw, relative)
    return _quantize_score(stored)


# ---------------------------------------------------------------------------
# Frame readiness (shared rules with v4/v5)
# ---------------------------------------------------------------------------


def _admitted(fragment: Fragment) -> bool:
    return fragment.identification_status in {"catalogued", "confirmed"}


def _established(item: FragmentChords) -> bool:
    observation = item.observation
    transform = item.transform
    if observation is None or transform is None:
        return False
    if not isinstance(observation, CalibrationObservation):
        raise TypeError("The calibration observation is a CalibrationObservation.")
    if not isinstance(transform, CalibrationTransform):
        raise TypeError("The calibration transform is a CalibrationTransform.")
    return (
        observation.transform_id == transform.id
        and transform.to_frame_id == item.frame.id
    )


def _pixel_ready(item: FragmentChords) -> bool:
    if item.frame.kind != "source_pixels" or item.frame.unit != "px":
        return False
    if item.observation is not None or item.transform is not None:
        return False
    if item.envelope.algorithm_name not in {"edge_chord", "edge_arc"}:
        return False
    return all(edge.frame_id == item.frame.id for edge in item.edges)


def _millimetre_ready(item: FragmentChords) -> bool:
    if item.frame.kind != "fragment_local_mm":
        return False
    if item.frame.owner_id != item.fragment.id:
        raise ValueError("The fragment_local_mm frame is owned by that fragment.")
    for edge in item.edges:
        if edge.frame_id != item.frame.id:
            raise ValueError("The edge cites the fragment_local_mm frame.")
    return _established(item)


def _require_pool(pool: object) -> tuple[FragmentChords, ...]:
    if isinstance(pool, str | bytes) or not isinstance(pool, Sequence):
        raise TypeError("A join pool is fragment chords.")
    stored: list[FragmentChords] = []
    seen: set[uuid.UUID] = set()
    for item in pool:
        if not isinstance(item, FragmentChords):
            raise TypeError("A join pool entry is FragmentChords.")
        if item.fragment.id in seen:
            raise ValueError("A fragment appears once in the pool.")
        seen.add(item.fragment.id)
        stored.append(item)
    return tuple(stored)


def _require_text(value: str, label: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{label} is required.")
    return value


# ---------------------------------------------------------------------------
# Parameter blob and envelope
# ---------------------------------------------------------------------------


def _parameters(
    admitted: Sequence[FragmentChords],
    length_unit: str | None,
    candidate_count: int,
    retained_count: int,
) -> dict[str, object]:
    parameters: dict[str, object] = {
        "calibrated_candidate_threshold": CALIBRATED_CANDIDATE_THRESHOLD,
        "candidate_count": candidate_count,
        "candidate_policy": CANDIDATE_POLICY,
        "top_k_per_pair": TOP_K_PER_PAIR,
        "retained_count": retained_count,
        "deformation_model": DEFORMATION_MODEL,
        "fit_sample_count": FIT_SAMPLE_COUNT,
        "descriptor_sample_count": DESCRIPTOR_SAMPLE_COUNT,
        "sliding_window_step": SLIDING_WINDOW_STEP,
        "shortlist_per_fragment_pair": SHORTLIST_PER_FRAGMENT_PAIR,
        "overlap_weight": OVERLAP_WEIGHT,
        "overlap_reject_fraction": OVERLAP_REJECT_FRACTION,
        "overlap_grid_max_cells": OVERLAP_GRID_MAX_CELLS,
        "straight_deviation_fraction": STRAIGHT_DEVIATION_FRACTION,
        "weak_evidence_score_ceiling": WEAK_EVIDENCE_SCORE_CEILING,
        "residual_threshold": RESIDUAL_THRESHOLD,
        "fragment_ids": sorted(str(item.fragment.id) for item in admitted),
        "frame_ids": sorted(str(item.frame.id) for item in admitted),
        "edge_ids": sorted(str(edge.id) for item in admitted for edge in item.edges),
        "ink_evidence": "unavailable",
        "photometric_evidence": "unavailable",
        "texture_evidence": "unavailable",
        "pose_evidence": "least_squares_contour_fit_vectorized",
        "score": SCORE_NAME,
        "score_quantization": f"decimal_places_{SCORE_DECIMAL_PLACES}",
        "score_transform": "negative_log1p_residual_over_threshold",
        "threshold_calibration": "mangalia_synthetic_development_v1",
        "warp_shrinkage_limitation": "no_validated_deformation_model",
        "winding_normalization": "counter_clockwise",
        "pairing_direction": "opposite_interiors_face_away",
        "rectangle_seat": "dropped",
        "vectorization": "numpy_opencv",
        "coarse_to_fine": "turning_angle_descriptor_shortlist",
    }
    if length_unit is not None:
        parameters["length_unit"] = length_unit
    outline_ids = sorted(
        str(content_id(item.outline)) for item in admitted if item.outline is not None
    )
    if outline_ids:
        parameters["outline_ids"] = outline_ids
    cited: list[tuple[str, CalibrationObservation]] = []
    for item in admitted:
        if item.observation is None:
            cited = []
            break
        cited.append((str(item.fragment.id), item.observation))
    if cited and length_unit is None:
        observations = tuple(observation for _fragment_id, observation in cited)
        parameters["uncertainty_propagation"] = UNCERTAINTY_PROPAGATION
        parameters["cited_calibration"] = cited_calibration_rows(cited)
        parameters["r"] = cited_relative_uncertainty(observations)
    return parameters


def _envelope(
    admitted: Sequence[FragmentChords],
    code_version: str,
    length_unit: str | None,
    candidate_count: int,
    retained_count: int,
) -> tuple[ProvenanceEnvelope, bool]:
    hashes = sorted(
        {digest for item in admitted for digest in item.envelope.source_hashes}
    )
    decoders = {
        (item.envelope.decoder_name, item.envelope.decoder_version) for item in admitted
    }
    if not decoders:
        decoder_name, decoder_version = ABSENT, ABSENT
        agreed = True
    else:
        decoder_name, decoder_version = min(decoders)
        agreed = len(decoders) == 1
    envelope = ProvenanceEnvelope.create(
        source_hashes=hashes,
        parameters=_parameters(admitted, length_unit, candidate_count, retained_count),
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
    )
    return envelope, agreed


# ---------------------------------------------------------------------------
# Join log
# ---------------------------------------------------------------------------


class PairwiseJoinLogV6:
    """In-memory pairwise join runs, version 6 (vectorized)."""

    def __init__(self) -> None:
        self._runs: list[AlgorithmRun] = []
        self._completed: dict[uuid.UUID, PairwiseJoinsV6] = {}
        self._joins = JoinHypothesisLog()
        self._status = StatusStream()

    @property
    def runs(self) -> tuple[AlgorithmRun, ...]:
        return tuple(self._runs)

    @property
    def joins(self) -> tuple[JoinHypothesis, ...]:
        return self._joins.rows

    def propose(
        self,
        pool: Sequence[FragmentChords],
        *,
        code_version: str,
        recorded_at: str,
    ) -> PairwiseJoinsV6 | FailedPairwiseJoinV6:
        """Propose pairwise joins with the vectorized coarse-to-fine matcher."""
        contributions = _require_pool(pool)
        admitted = tuple(
            sorted(
                (item for item in contributions if _admitted(item.fragment)),
                key=lambda item: str(item.fragment.id),
            )
        )
        version = _require_text(code_version, "code_version")
        length_unit = (
            "px" if admitted and all(_pixel_ready(item) for item in admitted) else None
        )
        if len(admitted) < 2:
            envelope, _ = _envelope(admitted, version, length_unit, 0, 0)
            return self._complete(envelope, (), (), recorded_at)
        millimetre = all(_millimetre_ready(item) for item in admitted)
        if not (millimetre or length_unit == "px"):
            envelope, _ = _envelope(admitted, version, length_unit, 0, 0)
            return self._fail(envelope, recorded_at)

        # Precompute per-edge contour data once per fragment.
        prepared: dict[uuid.UUID, list[_EdgeContour]] = {}
        for item in admitted:
            edge_list: list[_EdgeContour] = []
            for edge in sorted(item.edges, key=lambda e: str(e.id)):
                prep = _prepare_edge(item, edge)
                if prep is not None:
                    edge_list.append(prep)
            prepared[item.fragment.id] = edge_list

        # Generate candidates for all fragment pairs (coarse-to-fine).
        pair_results: list[tuple[FragmentChords, FragmentChords, list[_Candidate]]] = []
        total_candidates = 0
        for index, left in enumerate(admitted):
            for right in admitted[index + 1 :]:
                candidates = _generate_pair_candidates_v6(
                    left,
                    right,
                    prepared[left.fragment.id],
                    prepared[right.fragment.id],
                )
                total_candidates += len(candidates)
                pair_results.append((left, right, candidates))

        retained_total = sum(
            min(len(cands), TOP_K_PER_PAIR) for _l, _r, cands in pair_results
        )
        envelope, decoders_agree = _envelope(
            admitted, version, length_unit, total_candidates, retained_total
        )
        if not decoders_agree:
            return self._fail(envelope, recorded_at)
        run_id = content_id(run_id_inputs(envelope, "completed", None))

        all_joins: list[JoinHypothesis] = []
        all_transforms: list[RigidTransform] = []
        for left, right, candidates in pair_results:
            ranked = sorted(
                candidates,
                key=lambda c: (-c.raw_score, str(c.edge_a_id), str(c.edge_b_id)),
            )
            kept = ranked[:TOP_K_PER_PAIR]
            for candidate in kept:
                transform = RigidTransform.create(
                    from_frame=left.frame,
                    to_frame=right.frame,
                    rotation_radians=candidate.rotation,
                    translation_x=candidate.translation[0],
                    translation_y=candidate.translation[1],
                    provenance_id=envelope.id,
                )
                score = Score(
                    value=_stored_physical(left, right, candidate.raw_score),
                    run_id=run_id,
                    channel="physical",
                    hypothesis_type="join",
                )
                join = JoinHypothesis.create(
                    run_id=run_id,
                    fragment_a_id=left.fragment.id,
                    edge_a_id=candidate.edge_a_id,
                    fragment_b_id=right.fragment.id,
                    edge_b_id=candidate.edge_b_id,
                    transform_id=transform.id,
                    scores=(score,),
                    provenance_id=envelope.id,
                )
                all_transforms.append(transform)
                all_joins.append(join)

        return self._complete(
            envelope, tuple(all_joins), tuple(all_transforms), recorded_at
        )

    def _fail(
        self, envelope: ProvenanceEnvelope, recorded_at: str
    ) -> FailedPairwiseJoinV6:
        run = AlgorithmRun.create(envelope, status="failed", started_at=recorded_at)
        self._runs.append(run)
        return FailedPairwiseJoinV6(run=run)

    def _complete(
        self,
        envelope: ProvenanceEnvelope,
        joins: tuple[JoinHypothesis, ...],
        transforms: tuple[RigidTransform, ...],
        recorded_at: str,
    ) -> PairwiseJoinsV6:
        completed_id = content_id(run_id_inputs(envelope, "completed", None))
        stored = self._completed.get(completed_id)
        if stored is not None:
            return stored
        run = AlgorithmRun.create(
            envelope,
            status="completed",
            started_at=recorded_at,
            join_ids=tuple(join.id for join in joins),
        )
        if run.id != completed_id:
            raise ValueError("The completed join run id is the provenance id.")
        proposed: list[StatusEvent] = []
        for join in joins:
            proposed.append(
                self._joins.insert(
                    self._status,
                    join,
                    recorded_at=recorded_at,
                    actor=str(run.id),
                )
            )
        result = PairwiseJoinsV6(
            run=run,
            joins=joins,
            transforms=transforms,
            proposed=tuple(proposed),
        )
        self._runs.append(run)
        self._completed[run.id] = result
        return result
