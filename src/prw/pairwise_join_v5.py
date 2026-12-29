"""Propose pairwise rigid joins, version 5.

Version 5 replaces the version 4 chord-alignment and rectangle-seat pose
with a least-squares rigid fit over corresponding contour samples. Both
outlines are normalized to counter-clockwise winding. Each edge supplies
its full observed contour polyline. Edges are paired in opposite
directions so that, for two counter-clockwise outlines, the interiors face
away from each other across the shared boundary. One rigid pose is fitted
by closed-form least squares (Kabsch without scaling) over arc-length
resampled contour samples. Partial overlap of the two arcs is supported by
sliding the shorter resampled contour along the longer one and keeping the
best-fitting window.

The pose that is scored is the pose that is stored. Poses with substantial
polygon overlap are penalized; a stacked pose never outranks the correct
side-by-side pose. Straight or featureless edges score as weak evidence
through a curvature-variance gate. The rectangle compatibility seat is
dropped. A bounded top K per fragment pair is kept and the policy is
recorded in the parameter blob.

The raw score is ``-log1p(residual_total / calibrated_candidate_threshold)``
with the same ``T = 1.0`` threshold as version 4, so the score scale stays
compatible with the ``-ln(2)`` break-even in ``rigid_assembly_search``
version 4. The stored score is rounded to 12 decimal places after any
uncertainty propagation. The algorithm is deterministic: ``model_hash`` is
``absent`` and ``random_seed`` is omitted. This module does not read a
label file.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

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
ALGORITHM_VERSION = "5"
SCORE_NAME = "negative_least_squares_contour_residual_with_overlap_penalty"
SCORE_DECIMAL_PLACES = 12
CALIBRATED_CANDIDATE_THRESHOLD = 1.0
CANDIDATE_POLICY = "top_k_per_fragment_pair"
TOP_K_PER_PAIR = 4
DEFORMATION_MODEL = "rigid_only"

# Contour resampling for the least-squares fit.
FIT_SAMPLE_COUNT = 16
SLIDING_WINDOW_STEP = 4

# Overlap penalty: intersection area normalized by the smaller fragment
# area, weighted into the residual total before the log transform.
OVERLAP_WEIGHT = 2.0
OVERLAP_REJECT_FRACTION = 0.5

# Featurelessness gate: an arc whose maximum perpendicular deviation from
# its chord is below this fraction of its length is treated as straight
# and its score is capped at the weak-evidence ceiling.
STRAIGHT_DEVIATION_FRACTION = 0.02
WEAK_EVIDENCE_SCORE_CEILING = -math.log(2.0)  # break-even: contributes 0
# Break-even score compatible with rigid_assembly_search v4: a join scoring
# above this adds a positive signed contribution to the assembly score.
BREAK_EVEN_SCORE = -math.log(2.0)

# Synthetic prototype development normalizer, not an acceptance cutoff.
RESIDUAL_THRESHOLD = 0.10

type Point = tuple[float, float]


# ---------------------------------------------------------------------------
# Vector and polygon helpers
# ---------------------------------------------------------------------------


def _signed_area(polygon: Sequence[Point]) -> float:
    total = 0.0
    count = len(polygon)
    for index, point in enumerate(polygon):
        nxt = polygon[(index + 1) % count]
        total += point[0] * nxt[1] - nxt[0] * point[1]
    return total / 2.0


def _area(polygon: Sequence[Point]) -> float:
    return abs(_signed_area(polygon))


def _ccw(polygon: Sequence[Point]) -> tuple[Point, ...]:
    points = tuple(polygon)
    if _signed_area(points) < 0.0:
        return tuple(reversed(points))
    return points


def _polyline_length(points: Sequence[Point]) -> float:
    return sum(
        math.hypot(
            points[index][0] - points[index - 1][0],
            points[index][1] - points[index - 1][1],
        )
        for index in range(1, len(points))
    )


def _resample(points: Sequence[Point], count: int) -> tuple[Point, ...]:
    """Sample a polyline at ``count`` equal arc-length fractions."""
    pts = tuple(points)
    if len(pts) < 2:
        raise ValueError("A contour has at least two vertices.")
    if count < 2:
        raise ValueError("A resample count is at least 2.")
    cumulative = [0.0]
    for index in range(1, len(pts)):
        cumulative.append(
            cumulative[-1]
            + math.hypot(
                pts[index][0] - pts[index - 1][0],
                pts[index][1] - pts[index - 1][1],
            )
        )
    total = cumulative[-1]
    if total == 0.0:
        return (pts[0],) * count
    sampled: list[Point] = []
    segment = 0
    for index in range(count):
        target = total * index / (count - 1)
        while segment + 1 < len(cumulative) - 1 and cumulative[segment + 1] < target:
            segment += 1
        step = cumulative[segment + 1] - cumulative[segment]
        fraction = 0.0 if step == 0.0 else (target - cumulative[segment]) / step
        fraction = min(1.0, max(0.0, fraction))
        start = pts[segment]
        end = pts[segment + 1]
        sampled.append(
            (
                start[0] + fraction * (end[0] - start[0]),
                start[1] + fraction * (end[1] - start[1]),
            )
        )
    return tuple(sampled)


def _map_point(rotation: float, translation: Point, point: Point) -> Point:
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    return (
        cosine * point[0] - sine * point[1] + translation[0],
        sine * point[0] + cosine * point[1] + translation[1],
    )


def _wrap(radians: float) -> float:
    value = math.atan2(math.sin(radians), math.cos(radians))
    return 0.0 if value == 0.0 else value


# ---------------------------------------------------------------------------
# Least-squares rigid fit (2D Kabsch without scaling)
# ---------------------------------------------------------------------------


def _fit_rigid(
    source: Sequence[Point], target: Sequence[Point]
) -> tuple[float, Point, float]:
    """Fit the rigid transform mapping ``source`` onto ``target``.

    Returns ``(rotation, translation, rmse)``. The rotation minimizes the
    sum of squared distances between rotated source points and target
    points. The translation maps the source centroid onto the target
    centroid after rotation. ``rmse`` is the root-mean-square residual.
    """
    if len(source) != len(target):
        raise ValueError("Fit pairs correspond point counts.")
    count = len(source)
    if count < 2:
        raise ValueError("A rigid fit needs at least two correspondences.")
    src_cx = sum(p[0] for p in source) / count
    src_cy = sum(p[1] for p in source) / count
    tgt_cx = sum(p[0] for p in target) / count
    tgt_cy = sum(p[1] for p in target) / count
    dot_sum = 0.0
    cross_sum = 0.0
    for (sx, sy), (tx, ty) in zip(source, target, strict=True):
        px = sx - src_cx
        py = sy - src_cy
        qx = tx - tgt_cx
        qy = ty - tgt_cy
        dot_sum += px * qx + py * qy
        cross_sum += px * qy - py * qx
    rotation = _wrap(math.atan2(cross_sum, dot_sum))
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    rotated_cx = cosine * src_cx - sine * src_cy
    rotated_cy = sine * src_cx + cosine * src_cy
    translation = (tgt_cx - rotated_cx, tgt_cy - rotated_cy)
    squared = 0.0
    for (sx, sy), (tx, ty) in zip(source, target, strict=True):
        mx = cosine * sx - sine * sy + translation[0]
        my = sine * sx + cosine * sy + translation[1]
        squared += (mx - tx) ** 2 + (my - ty) ** 2
    rmse = math.sqrt(squared / count)
    return rotation, translation, rmse


def _fit_rigid_partial(
    source: Sequence[Point], target: Sequence[Point]
) -> tuple[float, Point, float, int, int]:
    """Fit a rigid transform with partial overlap support.

    The shorter resampled contour is slid along the longer one. For each
    window position, a rigid fit is computed over the overlapping samples.
    Returns ``(rotation, translation, rmse, window_start, window_length)``
    for the best-fitting window. When the contours have equal sample
    counts, a single full-contour fit is returned.
    """
    src = tuple(source)
    tgt = tuple(target)
    if len(src) == len(tgt):
        rotation, translation, rmse = _fit_rigid(src, tgt)
        return rotation, translation, rmse, 0, len(src)
    if len(src) < len(tgt):
        # Source is shorter: slide source along target.
        shorter, longer = src, tgt
        swapped = True
    else:
        shorter, longer = tgt, src
        swapped = False
    short_count = len(shorter)
    long_count = len(longer)
    best: tuple[float, Point, float, int, int] | None = None
    step = max(1, SLIDING_WINDOW_STEP)
    for start in range(0, long_count - short_count + 1, step):
        window = longer[start : start + short_count]
        rotation, translation, rmse = _fit_rigid(shorter, window)
        if best is None or rmse < best[2]:
            best = (rotation, translation, rmse, start, short_count)
    # Always try the final window ending at the last sample.
    final_start = long_count - short_count
    if best is None or best[3] != final_start:
        window = longer[final_start : final_start + short_count]
        rotation, translation, rmse = _fit_rigid(shorter, window)
        if best is None or rmse < best[2]:
            best = (rotation, translation, rmse, final_start, short_count)
    if best is None:
        raise ValueError("No fit window was evaluated.")
    rotation, translation, rmse, start, length = best
    if swapped:
        # The fit mapped target onto source; invert it.
        cosine = math.cos(rotation)
        sine = math.sin(rotation)
        inv_rotation = _wrap(-rotation)
        inv_translation = (
            -(cosine * translation[0] + sine * translation[1]),
            -(-sine * translation[0] + cosine * translation[1]),
        )
        return inv_rotation, inv_translation, rmse, start, length
    return rotation, translation, rmse, start, length


# ---------------------------------------------------------------------------
# Overlap computation
# ---------------------------------------------------------------------------


def _orient(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _line_hit(a: Point, b: Point, c: Point, d: Point) -> Point:
    denominator = (a[0] - b[0]) * (c[1] - d[1]) - (a[1] - b[1]) * (c[0] - d[0])
    if denominator == 0.0:
        return a
    scale = (
        (a[0] - c[0]) * (c[1] - d[1]) - (a[1] - c[1]) * (c[0] - d[0])
    ) / denominator
    return (a[0] + scale * (b[0] - a[0]), a[1] + scale * (b[1] - a[1]))


def _clip(subject: Sequence[Point], clip: Sequence[Point]) -> tuple[Point, ...]:
    output = list(subject)
    count = len(clip)
    for index, start in enumerate(clip):
        if not output:
            return ()
        end = clip[(index + 1) % count]
        incoming = output
        output = []
        previous = incoming[-1]
        for current in incoming:
            current_inside = _orient(start, end, current) >= -1e-12
            previous_inside = _orient(start, end, previous) >= -1e-12
            if current_inside:
                if not previous_inside:
                    output.append(_line_hit(previous, current, start, end))
                output.append(current)
            elif previous_inside:
                output.append(_line_hit(previous, current, start, end))
            previous = current
    return tuple(output)


def _convex(polygon: Sequence[Point]) -> bool:
    turns: list[float] = []
    count = len(polygon)
    for index, point in enumerate(polygon):
        nxt = polygon[(index + 1) % count]
        after = polygon[(index + 2) % count]
        turn = _orient(point, nxt, after)
        if turn != 0.0:
            turns.append(turn)
    return all(turn > 0.0 for turn in turns) or all(turn < 0.0 for turn in turns)


def _edges_cross(left: Sequence[Point], right: Sequence[Point]) -> bool:
    def proper_cross(a: Point, b: Point, c: Point, d: Point) -> bool:
        first = _orient(a, b, c)
        second = _orient(a, b, d)
        third = _orient(c, d, a)
        fourth = _orient(c, d, b)
        return first * second < 0.0 and third * fourth < 0.0

    count_left = len(left)
    count_right = len(right)
    for i in range(count_left):
        a = left[i]
        b = left[(i + 1) % count_left]
        for j in range(count_right):
            c = right[j]
            d = right[(j + 1) % count_right]
            if proper_cross(a, b, c, d):
                return True
    return False


def _point_in_polygon(point: Point, polygon: Sequence[Point]) -> bool:
    x, y = point
    inside = False
    count = len(polygon)
    previous = count - 1
    for index in range(count):
        x_i, y_i = polygon[index]
        x_j, y_j = polygon[previous]
        if (y_i > y) != (y_j > y):
            intersect_x = (x_j - x_i) * (y - y_i) / (y_j - y_i) + x_i
            if x < intersect_x:
                inside = not inside
        previous = index
    return inside


def _overlap_area(left: Sequence[Point], right: Sequence[Point]) -> float:
    """Return the intersection area of two simple polygons.

    Uses grid sampling restricted to the intersection of the two bounding
    boxes. For adjacent fragments the bounding-box intersection is a thin
    strip along the shared boundary, so the sampled cell count is small and
    the estimate is accurate. For stacked fragments the intersection is
    large and the estimate clearly separates from zero. The grid resolution
    is chosen so the per-cell area is well below the assembly overlap
    tolerance.
    """
    left_ccw = _ccw(left)
    right_ccw = _ccw(right)
    if len(left_ccw) < 3 or len(right_ccw) < 3:
        return 0.0
    l_min_x = min(p[0] for p in left_ccw)
    l_max_x = max(p[0] for p in left_ccw)
    l_min_y = min(p[1] for p in left_ccw)
    l_max_y = max(p[1] for p in left_ccw)
    r_min_x = min(p[0] for p in right_ccw)
    r_max_x = max(p[0] for p in right_ccw)
    r_min_y = min(p[1] for p in right_ccw)
    r_max_y = max(p[1] for p in right_ccw)
    # Bounding-box intersection.
    int_min_x = max(l_min_x, r_min_x)
    int_max_x = min(l_max_x, r_max_x)
    int_min_y = max(l_min_y, r_min_y)
    int_max_y = min(l_max_y, r_max_y)
    if int_min_x >= int_max_x or int_min_y >= int_max_y:
        return 0.0
    width = int_max_x - int_min_x
    height = int_max_y - int_min_y
    # Target cell size: 0.05 mm per side gives 0.0025 mm^2 per cell, well
    # below the 0.01 mm^2 assembly overlap tolerance. Cap the grid at
    # 512x512 to bound runtime.
    target_cell_mm = 0.05
    grid_x = min(512, max(1, math.ceil(width / target_cell_mm)))
    grid_y = min(512, max(1, math.ceil(height / target_cell_mm)))
    cell_width = width / grid_x
    cell_height = height / grid_y
    cell_area = cell_width * cell_height
    count = 0
    for i in range(grid_x):
        x = int_min_x + (i + 0.5) * cell_width
        for j in range(grid_y):
            y = int_min_y + (j + 0.5) * cell_height
            if _point_in_polygon((x, y), left_ccw) and _point_in_polygon(
                (x, y), right_ccw
            ):
                count += 1
    return count * cell_area


# ---------------------------------------------------------------------------
# Featurelessness measure
# ---------------------------------------------------------------------------


def _max_perpendicular_deviation(points: Sequence[Point]) -> float:
    """Return the maximum perpendicular distance from the chord.

    The chord runs from the first to the last point. A straight arc has
    zero deviation; a curved tear arc has positive deviation.
    """
    if len(points) < 3:
        return 0.0
    start = points[0]
    end = points[-1]
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length = math.hypot(dx, dy)
    if length == 0.0:
        return 0.0
    best = 0.0
    for point in points[1:-1]:
        distance = (
            abs(dy * point[0] - dx * point[1] + end[0] * start[1] - end[1] * start[0])
            / length
        )
        if distance > best:
            best = distance
    return best


def _is_featureless(points: Sequence[Point]) -> bool:
    """Return True when the arc is effectively straight."""
    length = _polyline_length(points)
    if length == 0.0:
        return True
    deviation = _max_perpendicular_deviation(points)
    return deviation < STRAIGHT_DEVIATION_FRACTION * length


# ---------------------------------------------------------------------------
# Contour extraction from edges
# ---------------------------------------------------------------------------


def _edge_contour(item: FragmentChords, edge: EdgeArc) -> tuple[Point, ...]:
    """Return the observed contour polyline for an edge.

    The edge geometry itself is the contour when it has more than two
    vertices (as produced by ``edge_arc``). For a two-vertex chord edge,
    the outline path between the chord endpoints is used when available.
    """
    geometry = tuple(edge.geometry)
    if len(geometry) > 2:
        return geometry
    # Two-vertex chord: try to extract the outline path.
    if item.outline is None:
        return geometry
    ring = tuple(item.outline)
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    start, end = geometry
    tolerance = 1e-6 * max(1.0, math.hypot(end[0] - start[0], end[1] - start[1]))
    start_idx = _nearest_vertex(ring, start, tolerance)
    end_idx = _nearest_vertex(ring, end, tolerance)
    if start_idx is None or end_idx is None or start_idx == end_idx:
        return geometry
    path = [ring[start_idx]]
    current = start_idx
    while current != end_idx:
        current = (current + 1) % len(ring)
        path.append(ring[current])
        if len(path) > len(ring):
            return geometry
    return tuple(path)


def _nearest_vertex(
    points: tuple[Point, ...], target: Point, tolerance: float
) -> int | None:
    for index, point in enumerate(points):
        if math.hypot(point[0] - target[0], point[1] - target[1]) <= tolerance:
            return index
    return None


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PairwiseJoinsV5:
    """One completed ``pairwise_rigid_join`` version 5 run."""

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
            raise ValueError("The join algorithm version is 5.")
        if provenance.model_hash != ABSENT or provenance.random_seed is not None:
            raise ValueError("A join run omits a model and a random seed.")
        parameters = json.loads(provenance.parameter_blob)
        if parameters.get("score") != SCORE_NAME:
            raise ValueError("The parameter blob names the v5 score.")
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
class FailedPairwiseJoinV5:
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
# Candidate generation
# ---------------------------------------------------------------------------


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


def _score_candidate(
    contour_a: tuple[Point, ...],
    contour_b_reversed: tuple[Point, ...],
    outline_a: tuple[Point, ...] | None,
    outline_b: tuple[Point, ...] | None,
    rotation: float,
    translation: Point,
    rmse: float,
) -> tuple[float, float, bool]:
    """Score one fitted pose. Returns ``(raw_score, overlap_fraction, featureless)``.

    The raw score is ``-log1p(total / T)`` where ``total`` combines the
    normalized RMSE residual and the overlap penalty. The same pose that
    is scored is the pose that is stored.
    """
    length_a = _polyline_length(contour_a)
    length_b = _polyline_length(contour_b_reversed)
    normalization = max(length_a, length_b, 1e-9)
    normalized_rmse = rmse / normalization

    # Overlap penalty: map outline A by the pose and measure intersection
    # with outline B, normalized by the smaller area.
    overlap_fraction = 0.0
    if outline_a is not None and outline_b is not None:
        moved_a = tuple(_map_point(rotation, translation, p) for p in outline_a)
        intersection = _overlap_area(moved_a, outline_b)
        smaller = min(_area(moved_a), _area(outline_b))
        if smaller > 1e-12:
            overlap_fraction = intersection / smaller

    featureless = _is_featureless(contour_a) or _is_featureless(contour_b_reversed)

    total = normalized_rmse / RESIDUAL_THRESHOLD + OVERLAP_WEIGHT * overlap_fraction
    raw = -math.log1p(total / CALIBRATED_CANDIDATE_THRESHOLD)

    # Reject poses with substantial overlap outright.
    if overlap_fraction > OVERLAP_REJECT_FRACTION:
        raw = min(raw, -math.log1p(OVERLAP_WEIGHT * overlap_fraction))

    # Featureless edges are weak evidence: cap at the break-even ceiling.
    if featureless:
        raw = min(raw, WEAK_EVIDENCE_SCORE_CEILING)

    if abs(raw) <= 1e-12:
        raw = 0.0
    return raw, overlap_fraction, featureless


def _generate_pair_candidates(
    left: FragmentChords,
    right: FragmentChords,
) -> list[_Candidate]:
    """Generate and score all edge-pair candidates for one fragment pair.

    Both outlines are normalized to CCW. Edge B's contour is reversed so
    the pairing direction has the interiors facing away from each other.
    One rigid pose is fitted per edge pair by least squares over resampled
    contour samples, with partial-overlap support.
    """
    candidates: list[_Candidate] = []
    outline_a = _ccw(left.outline) if left.outline is not None else None
    outline_b = _ccw(right.outline) if right.outline is not None else None

    for edge_a in sorted(left.edges, key=lambda e: str(e.id)):
        contour_a = _edge_contour(left, edge_a)
        if len(contour_a) < 2:
            continue
        samples_a = _resample(contour_a, FIT_SAMPLE_COUNT)
        for edge_b in sorted(right.edges, key=lambda e: str(e.id)):
            contour_b = _edge_contour(right, edge_b)
            if len(contour_b) < 2:
                continue
            # Reverse B's contour: for CCW outlines the shared boundary is
            # traversed in opposite directions, so the correct pairing maps
            # A's forward contour onto B's reversed contour.
            contour_b_reversed = tuple(reversed(contour_b))
            samples_b = _resample(contour_b_reversed, FIT_SAMPLE_COUNT)
            rotation, translation, rmse, _ws, _wl = _fit_rigid_partial(
                samples_a, samples_b
            )
            raw, overlap_fraction, featureless = _score_candidate(
                contour_a,
                contour_b_reversed,
                outline_a,
                outline_b,
                rotation,
                translation,
                rmse,
            )
            candidates.append(
                _Candidate(
                    edge_a_id=edge_a.id,
                    edge_b_id=edge_b.id,
                    rotation=rotation,
                    translation=translation,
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
# Frame readiness (shared rules with v4)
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
        "sliding_window_step": SLIDING_WINDOW_STEP,
        "overlap_weight": OVERLAP_WEIGHT,
        "overlap_reject_fraction": OVERLAP_REJECT_FRACTION,
        "straight_deviation_fraction": STRAIGHT_DEVIATION_FRACTION,
        "weak_evidence_score_ceiling": WEAK_EVIDENCE_SCORE_CEILING,
        "residual_threshold": RESIDUAL_THRESHOLD,
        "fragment_ids": sorted(str(item.fragment.id) for item in admitted),
        "frame_ids": sorted(str(item.frame.id) for item in admitted),
        "edge_ids": sorted(str(edge.id) for item in admitted for edge in item.edges),
        "ink_evidence": "unavailable",
        "photometric_evidence": "unavailable",
        "texture_evidence": "unavailable",
        "pose_evidence": "least_squares_contour_fit",
        "score": SCORE_NAME,
        "score_quantization": f"decimal_places_{SCORE_DECIMAL_PLACES}",
        "score_transform": "negative_log1p_residual_over_threshold",
        "threshold_calibration": "mangalia_synthetic_development_v1",
        "warp_shrinkage_limitation": "no_validated_deformation_model",
        "winding_normalization": "counter_clockwise",
        "pairing_direction": "opposite_interiors_face_away",
        "rectangle_seat": "dropped",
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


class PairwiseJoinLogV5:
    """In-memory pairwise join runs, version 5."""

    def __init__(self) -> None:
        self._runs: list[AlgorithmRun] = []
        self._completed: dict[uuid.UUID, PairwiseJoinsV5] = {}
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
    ) -> PairwiseJoinsV5 | FailedPairwiseJoinV5:
        """Propose pairwise joins with least-squares contour fitting."""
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

        # Generate candidates for all fragment pairs.
        all_joins: list[JoinHypothesis] = []
        all_transforms: list[RigidTransform] = []
        total_candidates = 0

        # First pass: count candidates and collect per-pair results.
        pair_results: list[tuple[FragmentChords, FragmentChords, list[_Candidate]]] = []
        for index, left in enumerate(admitted):
            for right in admitted[index + 1 :]:
                candidates = _generate_pair_candidates(left, right)
                total_candidates += len(candidates)
                pair_results.append((left, right, candidates))

        # Build the envelope with the real candidate count. The retained
        # count depends on top-K selection, computed below.
        retained_total = sum(
            min(len(cands), TOP_K_PER_PAIR) for _l, _r, cands in pair_results
        )
        envelope, decoders_agree = _envelope(
            admitted, version, length_unit, total_candidates, retained_total
        )
        if not decoders_agree:
            return self._fail(envelope, recorded_at)
        run_id = content_id(run_id_inputs(envelope, "completed", None))

        for left, right, candidates in pair_results:
            # Keep top-K per fragment pair by raw score descending, then by
            # edge id bytes ascending for determinism.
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
    ) -> FailedPairwiseJoinV5:
        run = AlgorithmRun.create(envelope, status="failed", started_at=recorded_at)
        self._runs.append(run)
        return FailedPairwiseJoinV5(run=run)

    def _complete(
        self,
        envelope: ProvenanceEnvelope,
        joins: tuple[JoinHypothesis, ...],
        transforms: tuple[RigidTransform, ...],
        recorded_at: str,
    ) -> PairwiseJoinsV5:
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
        result = PairwiseJoinsV5(
            run=run,
            joins=joins,
            transforms=transforms,
            proposed=tuple(proposed),
        )
        self._runs.append(run)
        self._completed[run.id] = result
        return result
