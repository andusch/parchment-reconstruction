"""Propose pairwise rigid joins for an admitted fragment pool.

Stage 5 in ``docs/ALGORITHM.md`` proposes ``JoinHypothesis`` rows with a
rigid relative pose and a ``physical`` score. The implemented algorithm is
``pairwise_rigid_join`` version ``4``. The parameter blob records the score
``negative_multiscale_contour_residual``. Each edge supplies its observed
outline path between the chord endpoints. If that path is unavailable, the
two chord endpoints are the contour and the blob records the limitation.
No vertices or pixels are invented.

The score resamples each contour at 4, 8, and 16 equal arc-length
fractions. At each sample count it measures symmetric nearest-sample
distance, normalized by the longer contour, and tangent/normal
disagreement. It adds relative length coverage. The blob records the scale
weights, residual thresholds, and normal and coverage weights. The raw
score is ``-log1p(total / calibrated_candidate_threshold)``. The calibrated
threshold normalizes the score. It is not an admission cutoff. Every
candidate stays proposed and the blob records ``retain_all_candidates``.
These are sampled contour residuals, not exact point-to-segment distances,
probabilities, or proof that the edges meet.

The stored score is rounded to 12 decimal places after any uncertainty
propagation. This removes platform libm last-bit differences before content
ids are computed. The parameter blob records ``score_quantization`` as
``decimal_places_12``. Quantization can create exact ties, which keep the
existing content-derived id tie-break.

On a calibrated run the raw result is ``s_raw``. Each cited source image
contributes ``r_i = uncertainty_i / pixels_per_mm_i``. The join uses
``r = max(r_i)`` over its two fragments. The stored ``physical`` score is
``s_raw * (1 + r)`` when ``s_raw`` is negative, and ``0`` when ``s_raw`` is
``0``. The blob records ``uncertainty_propagation``
``relative_scale_penalty``, each cited ``pixels_per_mm``, each cited
``uncertainty``, and ``r``. Texture, ink, and photometric evidence are
unavailable from the current inputs. The deformation model is rigid only;
no validated warp or shrinkage model is claimed.

``detected`` fragments are skipped. Fewer than two admitted fragments
(``catalogued`` or ``confirmed``) completes with an empty join list and no
pose. Each unordered pair of edges from two different admitted fragments
yields two ``proposed`` joins, one per endpoint pairing. Fragment A is the
lesser id string. A chord pose rotates chord A so its stored direction
matches the chosen direction of chord B, then translates midpoints, from A's
``fragment_local_mm`` frame into B's. The first pairing uses B's stored
direction and the second uses B reversed. There is no residual cutoff.

When both outlines have a minimum-area rectangle and the chord pose with the
smaller rectangle thickness still overlaps, that pairing's stored pose is
replaced. The replacement seats the best-matched rectangle sides so the
rectangles touch on the exterior without turning the fragment over. The seat
is the one most opposed to that overlapping chord alignment, unless both
flats lie off center toward the same end of their rectangles. A clockwise
outline stores a left-edge flat pointing up and a right-edge flat pointing
down, so the uncorrected direction seats the shared cut on the left edge and
the outer borders on the right edge. When the flats agree, the reference is
reversed if that shared offset points up, and the outer borders are not the
seat. The other pairing keeps its chord pose. A chord pose that already has
no rectangle overlap is kept. Rectangle geometry remains only in this
compatibility pose seat and its overlap check. Neither rectangle overlap nor
chord-length gap contributes to the physical score. Both endpoint poses stay
candidate hypotheses and are scored independently.

A pool of ``fragment_local_mm`` edges with a calibration observation on
each fragment is ranked in millimetres. The parameter blob of that run
does not record ``length_unit``. A pool whose frames are all
``source_pixels``, and that carries no calibration observation, is ranked
in pixels. That blob records ``length_unit`` ``px``. The pose translation
is in pixels and is not an object-millimetre pose. A claim is not a
calibration observation. Mixed frames, a millimetre frame without
calibration, or disagreeing decoder names or versions fail the run under
its own id and emit no pose. ``model_hash`` is ``absent`` and
``random_seed`` is omitted. This module does not read a label file.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from prw.frames import CoordinateFrame
from prw.identity import ABSENT, content_id
from prw.joins import EdgeArc, JoinHypothesis, JoinHypothesisLog, RigidTransform
from prw.outlines import Fragment, FragmentOutlineRevision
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
ALGORITHM_VERSION = "4"
SCORE_NAME = "negative_multiscale_contour_residual"
SCORE_DECIMAL_PLACES = 12
POSE_NAME = "exterior_side"
POSE_SAMPLES = 8
CONTOUR_SCALES = (4, 8, 16)
SCALE_WEIGHTS = (0.25, 0.35, 0.40)
# Synthetic prototype development normalizers, not acceptance cutoffs or a
# validated calibration on an approved Mangalia development/evaluation split.
RESIDUAL_THRESHOLDS = (0.05, 0.10, 0.20)
NORMAL_WEIGHT = 0.20
COVERAGE_WEIGHT = 0.25
CALIBRATED_CANDIDATE_THRESHOLD = 1.0
CANDIDATE_POLICY = "retain_all_candidates"
CANDIDATE_POLICY_CAPPED = "top_k_per_pair"
DEFORMATION_MODEL = "rigid_only"
# A shared boundary leaves no measurable rectangle area. Rectangles are used
# only by the compatibility pose seat, never by the physical score.
_TOUCH_MM = 1e-6
type Point = tuple[float, float]
type Chord = tuple[Point, Point]
type Rectangle = tuple[Point, Point, Point, Point]


def _require_text(value: str, label: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{label} is required.")
    return value


def _canonical(value: float) -> float:
    if value == 0.0:
        return 0.0
    return value


def _fragment_sort_key(item: FragmentChords) -> str:
    return str(item.fragment.id)


def _edge_sort_key(edge: EdgeArc) -> str:
    return str(edge.id)


def _admitted(fragment: Fragment) -> bool:
    return fragment.identification_status in {"catalogued", "confirmed"}


def _endpoints(edge: EdgeArc) -> Chord:
    if len(edge.geometry) != 2:
        raise ValueError("A pairwise chord has two endpoints.")
    start, end = edge.geometry
    if math.hypot(end[0] - start[0], end[1] - start[1]) == 0.0:
        raise ValueError("A pairwise chord has a positive length.")
    return start, end


def _length(chord: Chord) -> float:
    start, end = chord
    return math.hypot(end[0] - start[0], end[1] - start[1])


def _angle(chord: Chord) -> float:
    start, end = chord
    return math.atan2(end[1] - start[1], end[0] - start[0])


def _wrap(radians: float) -> float:
    return _canonical(math.atan2(math.sin(radians), math.cos(radians)))


def _midpoint(chord: Chord) -> Point:
    start, end = chord
    return ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0)


def _gap(chord_a: Chord, chord_b: Chord) -> float:
    return abs(_length(chord_a) - _length(chord_b))


def _motion(chord_a: Chord, chord_b: Chord) -> tuple[float, Point]:
    rotation = _wrap(_angle(chord_b) - _angle(chord_a))
    mid_a = _midpoint(chord_a)
    mid_b = _midpoint(chord_b)
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    rotated_x = cosine * mid_a[0] - sine * mid_a[1]
    rotated_y = sine * mid_a[0] + cosine * mid_a[1]
    return rotation, (
        _canonical(mid_b[0] - rotated_x),
        _canonical(mid_b[1] - rotated_y),
    )


def _transform(
    frame_a: CoordinateFrame,
    frame_b: CoordinateFrame,
    rotation: float,
    translation: Point,
    provenance_id: uuid.UUID,
) -> RigidTransform:
    return RigidTransform.create(
        from_frame=frame_a,
        to_frame=frame_b,
        rotation_radians=rotation,
        translation_x=translation[0],
        translation_y=translation[1],
        provenance_id=provenance_id,
    )


def _pose(
    chord_a: Chord,
    chord_b: Chord,
    frame_a: CoordinateFrame,
    frame_b: CoordinateFrame,
    provenance_id: uuid.UUID,
) -> RigidTransform:
    rotation, translation = _motion(chord_a, chord_b)
    return _transform(frame_a, frame_b, rotation, translation, provenance_id)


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


def _candidate_count(admitted: Sequence[FragmentChords]) -> int:
    return sum(
        len(left.edges) * len(right.edges) * 2
        for index, left in enumerate(admitted)
        for right in admitted[index + 1 :]
    )


def _parameters(
    admitted: Sequence[FragmentChords],
    length_unit: str | None,
    contours: _ContourPool | None = None,
    max_candidates_per_pair: int | None = None,
) -> dict[str, object]:
    candidate_count = _candidate_count(admitted)
    analysis_computed = contours is not None and candidate_count > 0
    if contours is None:
        has_outlines = False
        limitations = ["contour_analysis_not_run"] if candidate_count else []
    else:
        limitations = list(contours.limitations)
        has_outlines = analysis_computed and not limitations
    capped = max_candidates_per_pair is not None
    parameters: dict[str, object] = {
        "calibrated_candidate_threshold": CALIBRATED_CANDIDATE_THRESHOLD,
        "candidate_count": candidate_count,
        "candidate_policy": (CANDIDATE_POLICY_CAPPED if capped else CANDIDATE_POLICY),
        "contour_evidence": (
            "not_computed"
            if not analysis_computed
            else "outline_arc_length"
            if has_outlines
            else "mixed_outline_and_edge_endpoints"
        ),
        "contour_scales": list(CONTOUR_SCALES),
        "coverage_weight": COVERAGE_WEIGHT,
        "deformation_model": DEFORMATION_MODEL,
        "edge_normal_evidence": (
            "not_computed"
            if not analysis_computed
            else "sampled_contour_tangents"
            if has_outlines
            else "sampled_chord_tangents"
        ),
        "evidence_limitations": limitations,
        "fragment_ids": sorted(_fragment_sort_key(item) for item in admitted),
        "frame_ids": sorted(str(item.frame.id) for item in admitted),
        "edge_ids": sorted(
            _edge_sort_key(edge) for item in admitted for edge in item.edges
        ),
        "ink_evidence": "unavailable",
        "normal_weight": NORMAL_WEIGHT,
        "photometric_evidence": "unavailable",
        "pose_evidence": "compatibility_exterior_seat",
        "pose_samples": POSE_SAMPLES,
        "residual_thresholds": list(RESIDUAL_THRESHOLDS),
        "scale_weights": list(SCALE_WEIGHTS),
        "score": SCORE_NAME,
        "score_quantization": f"decimal_places_{SCORE_DECIMAL_PLACES}",
        "score_transform": "negative_log1p_residual_over_threshold",
        "score_uses_chord_gap": False,
        "score_uses_rectangle": False,
        "seat": POSE_NAME,
        "texture_evidence": "unavailable",
        "threshold_calibration": "mangalia_synthetic_development_v1",
        "warp_shrinkage_limitation": "no_validated_deformation_model",
    }
    if capped:
        parameters["max_candidates_per_pair"] = max_candidates_per_pair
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
    contours: _ContourPool | None = None,
    max_candidates_per_pair: int | None = None,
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
        parameters=_parameters(
            admitted,
            length_unit,
            contours,
            max_candidates_per_pair,
        ),
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
    )
    return envelope, agreed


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
    """True for an uncalibrated chord trace in ``source_pixels``.

    A calibration observation on a pixel frame is not a pixel rank. Edges
    that cite another frame are not a pixel rank. An outline that was not
    traced by ``edge_chord`` is not a pixel rank, so a missing scale on
    ``recall`` still fails instead of ranking an empty segment.
    """
    if item.frame.kind != "source_pixels" or item.frame.unit != "px":
        return False
    if item.observation is not None or item.transform is not None:
        return False
    if item.envelope.algorithm_name != "edge_chord":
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


@dataclass(frozen=True, slots=True)
class ChordRecords:
    """Outline and edge rows kept with one fragment's chords.

    Callers that only propose joins leave this off the pool entry. A rank
    that is written into a project fills it, including each edge's status
    event. ``scale_run`` is set when the ranked outline is in
    ``fragment_local_mm``. The source outline is the pixel revision.
    """

    edge_run: AlgorithmRun
    edge_status: tuple[StatusEvent, ...]
    ranked_outline: FragmentOutlineRevision
    ranked_outline_status: StatusEvent
    scale_run: AlgorithmRun | None = None
    source_frame: CoordinateFrame | None = None
    source_outline: FragmentOutlineRevision | None = None
    source_outline_status: StatusEvent | None = None
    source_run: AlgorithmRun | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.edge_run, AlgorithmRun):
            raise TypeError("The edge run is an AlgorithmRun.")
        if not isinstance(self.ranked_outline, FragmentOutlineRevision):
            raise TypeError("The ranked outline is a FragmentOutlineRevision.")
        if not isinstance(self.ranked_outline_status, StatusEvent):
            raise TypeError("The outline status is a StatusEvent.")
        if self.ranked_outline_status.target_id != self.ranked_outline.id:
            raise ValueError("The outline status cites that outline.")
        if self.scale_run is not None and not isinstance(self.scale_run, AlgorithmRun):
            raise TypeError("The scale run is an AlgorithmRun.")
        if self.source_frame is not None and not isinstance(
            self.source_frame, CoordinateFrame
        ):
            raise TypeError("The source frame is a CoordinateFrame.")
        if (self.source_outline is None) != (self.source_outline_status is None):
            raise ValueError("A source outline is stored with its status event.")
        if self.source_outline is not None and not isinstance(
            self.source_outline, FragmentOutlineRevision
        ):
            raise TypeError("The source outline is a FragmentOutlineRevision.")
        if (
            self.source_outline is not None
            and self.source_outline_status is not None
            and self.source_outline_status.target_id != self.source_outline.id
        ):
            raise ValueError("The source outline status cites that outline.")
        if self.source_run is not None and not isinstance(
            self.source_run, AlgorithmRun
        ):
            raise TypeError("The source run is an AlgorithmRun.")
        if isinstance(self.edge_status, str | bytes) or not isinstance(
            self.edge_status, tuple
        ):
            raise TypeError("Edge status events are a tuple.")
        for event in self.edge_status:
            if not isinstance(event, StatusEvent):
                raise TypeError("Edge status events are StatusEvent rows.")


@dataclass(frozen=True, slots=True)
class FragmentChords:
    """Edges of one fragment and the calibration that established their frame.

    ``observation`` and ``transform`` are omitted when calibration is missing.
    ``outline`` is the fragment polygon in the edge frame. It is omitted
    when the caller has no outline. A pixel outline is in ``source_pixels``
    and is not a millimetre polygon. ``records`` is omitted unless the
    caller kept the outline run and each edge status event. A ``detected``
    fragment is still recorded here so the pool can skip it. See stage 5 in
    ``docs/ALGORITHM.md``.
    """

    fragment: Fragment
    frame: CoordinateFrame
    edges: tuple[EdgeArc, ...]
    envelope: ProvenanceEnvelope
    observation: CalibrationObservation | None = None
    transform: CalibrationTransform | None = None
    outline: tuple[Point, ...] | None = None
    records: ChordRecords | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.fragment, Fragment):
            raise TypeError("A join pool entry cites a Fragment.")
        if not isinstance(self.frame, CoordinateFrame):
            raise TypeError("The edge frame is a CoordinateFrame.")
        if not isinstance(self.envelope, ProvenanceEnvelope):
            raise TypeError("The edge envelope is a ProvenanceEnvelope.")
        if isinstance(self.edges, str | bytes) or not isinstance(self.edges, tuple):
            raise TypeError("Edges are EdgeArc rows.")
        for edge in self.edges:
            if not isinstance(edge, EdgeArc):
                raise TypeError("Edges are EdgeArc rows.")
            if edge.provenance_id != self.envelope.id:
                raise ValueError("An edge cites its envelope.")
        if self.observation is not None and not isinstance(
            self.observation, CalibrationObservation
        ):
            raise TypeError("The calibration observation is a CalibrationObservation.")
        if self.transform is not None and not isinstance(
            self.transform, CalibrationTransform
        ):
            raise TypeError("The calibration transform is a CalibrationTransform.")
        if self.outline is not None:
            _require_outline(self.outline)
        if self.records is None:
            return
        if not isinstance(self.records, ChordRecords):
            raise TypeError("Chord records are a ChordRecords.")
        if self.records.edge_run.provenance.id != self.envelope.id:
            raise ValueError("The edge run cites the chord envelope.")
        if self.records.ranked_outline.frame_id != self.frame.id:
            raise ValueError("The ranked outline cites the edge frame.")
        if len(self.records.edge_status) != len(self.edges):
            raise ValueError("Each edge is stored with its status event.")
        for edge, event in zip(self.edges, self.records.edge_status, strict=True):
            if event.target_id != edge.id:
                raise ValueError("The edge status cites that edge.")


@dataclass(frozen=True, slots=True)
class PairwiseJoins:
    """One completed ``pairwise_rigid_join`` run and the joins it inserted.

    An empty ``joins`` tuple is a completed run with fewer than two admitted
    fragments, or with no edge pair. No pose is stored. See stage 5 in
    ``docs/ALGORITHM.md``.
    """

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
            raise ValueError("The join algorithm version is 4.")
        if provenance.model_hash != ABSENT or provenance.random_seed is not None:
            raise ValueError("A join run omits a model and a random seed.")
        parameters = json.loads(provenance.parameter_blob)
        if parameters.get("score") != SCORE_NAME:
            raise ValueError("The parameter blob names multiscale contour residual.")
        if parameters.get("score_quantization") != (
            f"decimal_places_{SCORE_DECIMAL_PLACES}"
        ):
            raise ValueError("The parameter blob records score quantization.")
        if parameters.get("contour_scales") != list(CONTOUR_SCALES):
            raise ValueError("The parameter blob records contour_scales.")
        if parameters.get("pose_samples") != POSE_SAMPLES:
            raise ValueError("The parameter blob records pose_samples.")
        policy = parameters.get("candidate_policy")
        if policy == CANDIDATE_POLICY:
            if parameters.get("candidate_count") != len(self.joins):
                raise ValueError("The completed run keeps every candidate.")
        elif policy == CANDIDATE_POLICY_CAPPED:
            cap = parameters.get("max_candidates_per_pair")
            if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
                raise ValueError("The parameter blob records the candidate cap.")
            generated = parameters.get("candidate_count")
            if isinstance(generated, bool) or not isinstance(generated, int):
                raise ValueError("The parameter blob records the candidate count.")
            if len(self.joins) > generated:
                raise ValueError("A capped run stores no more than it generated.")
            _check_pair_cap(self.joins, cap)
        else:
            raise ValueError("The parameter blob records the candidate policy.")
        if parameters.get("deformation_model") != DEFORMATION_MODEL:
            raise ValueError("The parameter blob records the rigid-model limitation.")
        if parameters.get("seat") != POSE_NAME:
            raise ValueError("The parameter blob names exterior_side.")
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
class FailedPairwiseJoin:
    """A failed join run. No pose is stored.

    ``run.attempt_id`` is set. The run id is not the id a later completed
    run of the same inputs would take. See stage 5 in ``docs/ALGORITHM.md``.
    """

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


class PairwiseJoinLog:
    """In-memory pairwise join runs. ``AlgorithmRun`` does not gain ``edge_ids``.

    A repeated completed run returns the stored joins. Join ids are the
    content-derived ids of those hypotheses.
    """

    def __init__(self) -> None:
        self._runs: list[AlgorithmRun] = []
        self._completed: dict[uuid.UUID, PairwiseJoins] = {}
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
        max_candidates_per_pair: int | None = None,
    ) -> PairwiseJoins | FailedPairwiseJoin:
        """Propose pairwise joins, or record a failed run.

        ``detected`` fragments are not paired. Fewer than two admitted
        fragments completes with no joins and no pose. A millimetre frame
        without calibration, a mix of pixel and millimetre frames, or
        disagreeing decoder names or versions fails the run and emits no
        pose. An uncalibrated ``source_pixels`` pool completes in pixels.

        ``max_candidates_per_pair`` caps the stored candidates per fragment
        pair at K, chosen by the existing v4 order and tie-break. Scores and
        poses are not changed. When it is None every candidate is stored.
        """
        if max_candidates_per_pair is not None:
            if isinstance(max_candidates_per_pair, bool) or not isinstance(
                max_candidates_per_pair, int
            ):
                raise TypeError("max_candidates_per_pair is an integer.")
            if max_candidates_per_pair < 1:
                raise ValueError("max_candidates_per_pair is at least 1.")
        contributions = _require_pool(pool)
        admitted = tuple(
            sorted(
                (item for item in contributions if _admitted(item.fragment)),
                key=_fragment_sort_key,
            )
        )
        version = _require_text(code_version, "code_version")
        length_unit = (
            "px" if admitted and all(_pixel_ready(item) for item in admitted) else None
        )
        envelope, decoders_agree = _envelope(
            admitted, version, length_unit, None, max_candidates_per_pair
        )
        if len(admitted) < 2:
            return self._complete(envelope, (), (), recorded_at)
        millimetre = all(_millimetre_ready(item) for item in admitted)
        if not decoders_agree or not (millimetre or length_unit == "px"):
            return self._fail(envelope, recorded_at)
        contours = _build_contours(admitted)
        envelope, decoders_agree = _envelope(
            admitted, version, length_unit, contours, max_candidates_per_pair
        )
        if not decoders_agree:
            return self._fail(envelope, recorded_at)
        joins, transforms = _candidates(admitted, envelope, contours)
        if max_candidates_per_pair is not None:
            joins, transforms = _cap_candidates(
                joins, transforms, max_candidates_per_pair
            )
        return self._complete(envelope, joins, transforms, recorded_at)

    def _fail(
        self,
        envelope: ProvenanceEnvelope,
        recorded_at: str,
    ) -> FailedPairwiseJoin:
        run = AlgorithmRun.create(envelope, status="failed", started_at=recorded_at)
        self._runs.append(run)
        return FailedPairwiseJoin(run=run)

    def _complete(
        self,
        envelope: ProvenanceEnvelope,
        joins: tuple[JoinHypothesis, ...],
        transforms: tuple[RigidTransform, ...],
        recorded_at: str,
    ) -> PairwiseJoins:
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
        result = PairwiseJoins(
            run=run,
            joins=joins,
            transforms=transforms,
            proposed=tuple(proposed),
        )
        self._runs.append(run)
        self._completed[run.id] = result
        return result


def _require_outline(outline: tuple[Point, ...]) -> None:
    if len(outline) < 3:
        raise ValueError("An outline polygon has at least three vertices.")
    for point in outline:
        if (
            isinstance(point, str | bytes)
            or not isinstance(point, tuple)
            or len(point) != 2
        ):
            raise TypeError("An outline vertex is an x and a y.")
        for coordinate in point:
            if isinstance(coordinate, bool) or not isinstance(coordinate, int | float):
                raise TypeError("An outline coordinate is a finite number.")
            if not math.isfinite(float(coordinate)):
                raise ValueError("An outline coordinate is a finite number.")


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


def _orient(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _hull(points: Sequence[Point]) -> tuple[Point, ...]:
    ordered = sorted(set(points))
    if len(ordered) <= 1:
        return tuple(ordered)

    def build(vertices: Sequence[Point]) -> list[Point]:
        chain: list[Point] = []
        for point in vertices:
            while len(chain) >= 2 and _orient(chain[-2], chain[-1], point) <= 0.0:
                chain.pop()
            chain.append(point)
        return chain

    lower = build(ordered)
    upper = build(tuple(reversed(ordered)))
    return tuple(lower[:-1] + upper[:-1])


def _placed(
    origin: Point,
    along_x: float,
    along_y: float,
    across_x: float,
    across_y: float,
    along_at: float,
    across_at: float,
) -> Point:
    return (
        origin[0] + along_at * along_x + across_at * across_x,
        origin[1] + along_at * along_y + across_at * across_y,
    )


def _rectangle(outline: tuple[Point, ...] | None) -> Rectangle | None:
    """Return the rectangle used by the compatibility pose seat, or none.

    Rectangle geometry does not contribute to the physical score. A polygon
    with no area has no rectangle.
    """
    if outline is None:
        return None
    hull = _hull(outline)
    if len(hull) < 3:
        return None
    best: tuple[float, float, Rectangle] | None = None
    count = len(hull)
    for index, start in enumerate(hull):
        end = hull[(index + 1) % count]
        dx_coord = end[0] - start[0]
        dy_coord = end[1] - start[1]
        length = math.hypot(dx_coord, dy_coord)
        if length == 0.0:
            continue
        along_x = dx_coord / length
        along_y = dy_coord / length
        across_x = -along_y
        across_y = along_x
        along = [
            (point[0] - start[0]) * along_x + (point[1] - start[1]) * along_y
            for point in hull
        ]
        across = [
            (point[0] - start[0]) * across_x + (point[1] - start[1]) * across_y
            for point in hull
        ]
        min_along, max_along = min(along), max(along)
        min_across, max_across = min(across), max(across)
        area = (max_along - min_along) * (max_across - min_across)
        angle = _angle((start, end))
        fitted = (
            _placed(start, along_x, along_y, across_x, across_y, min_along, min_across),
            _placed(start, along_x, along_y, across_x, across_y, max_along, min_across),
            _placed(start, along_x, along_y, across_x, across_y, max_along, max_across),
            _placed(start, along_x, along_y, across_x, across_y, min_along, max_across),
        )
        if best is None or area < best[0] or (area == best[0] and angle < best[1]):
            best = (area, angle, fitted)
    if best is None or best[0] == 0.0:
        return None
    ordered = _ccw(best[2])
    return (ordered[0], ordered[1], ordered[2], ordered[3])


def _samples(chord: Chord) -> tuple[Point, ...]:
    start, end = chord
    last = POSE_SAMPLES - 1
    return tuple(
        (
            start[0] + (end[0] - start[0]) * index / last,
            start[1] + (end[1] - start[1]) * index / last,
        )
        for index in range(POSE_SAMPLES)
    )


def _mean_distance(left: Sequence[Point], right: Sequence[Point]) -> float:
    return sum(
        math.hypot(a[0] - b[0], a[1] - b[1]) for a, b in zip(left, right, strict=True)
    ) / len(left)


def _map_point(rotation: float, translation: Point, point: Point) -> Point:
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    return (
        cosine * point[0] - sine * point[1] + translation[0],
        sine * point[0] + cosine * point[1] + translation[1],
    )


def _sides(rectangle: Rectangle) -> tuple[Chord, ...]:
    return tuple((rectangle[index], rectangle[(index + 1) % 4]) for index in range(4))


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


def _overlap_thickness(
    left: Rectangle | None,
    right: Rectangle | None,
    rotation: float,
    translation: Point,
) -> float:
    """Intersection area over the square root of the smaller rectangle.

    The unit is the shared frame unit: millimetres, or pixels when the
    pool is ``source_pixels``. Boundary contact is zero area. The term is
    zero when either rectangle is absent.
    """
    if left is None or right is None:
        return 0.0
    moved = _ccw(tuple(_map_point(rotation, translation, point) for point in left))
    other = _ccw(right)
    shared = _area(_clip(moved, other))
    base = math.sqrt(min(_area(moved), _area(other)))
    if base == 0.0 or shared == 0.0:
        return 0.0
    return shared / base


@dataclass(frozen=True, slots=True)
class _Contour:
    """One edge's observed vertices and deterministic arc-length samples."""

    points: tuple[Point, ...]
    samples: tuple[tuple[Point, ...], ...]
    sample_tangents: tuple[tuple[Point, ...], ...]
    length: float
    source: str


@dataclass(frozen=True, slots=True)
class _ContourPool:
    """Contours owned by one join run, keyed by fragment and edge id."""

    by_fragment: dict[uuid.UUID, dict[uuid.UUID, _Contour]]
    limitations: tuple[str, ...]


def _polyline_length(points: Sequence[Point]) -> float:
    return sum(
        math.hypot(
            points[index][0] - points[index - 1][0],
            points[index][1] - points[index - 1][1],
        )
        for index in range(1, len(points))
    )


def _resample(points: tuple[Point, ...], count: int) -> tuple[Point, ...]:
    """Sample a polyline at equal arc-length fractions, including endpoints."""
    if len(points) < 2:
        raise ValueError("A contour has at least two vertices.")
    cumulative = [0.0]
    for index in range(1, len(points)):
        cumulative.append(
            cumulative[-1]
            + math.hypot(
                points[index][0] - points[index - 1][0],
                points[index][1] - points[index - 1][1],
            )
        )
    total = cumulative[-1]
    if total == 0.0:
        return (points[0],) * count
    sampled: list[Point] = []
    segment = 0
    for index in range(count):
        target = total * index / (count - 1)
        while segment + 1 < len(cumulative) - 1 and cumulative[segment + 1] < target:
            segment += 1
        step = cumulative[segment + 1] - cumulative[segment]
        fraction = 0.0 if step == 0.0 else (target - cumulative[segment]) / step
        fraction = min(1.0, max(0.0, fraction))
        start = points[segment]
        end = points[segment + 1]
        sampled.append(
            (
                start[0] + fraction * (end[0] - start[0]),
                start[1] + fraction * (end[1] - start[1]),
            )
        )
    return tuple(sampled)


def _tangents(samples: tuple[Point, ...]) -> tuple[Point, ...]:
    """Return unit tangents at samples, with zero for a repeated point."""
    found: list[Point] = []
    last = len(samples) - 1
    for index in range(len(samples)):
        before = samples[max(0, index - 1)]
        after = samples[min(last, index + 1)]
        dx_coord = after[0] - before[0]
        dy_coord = after[1] - before[1]
        length = math.hypot(dx_coord, dy_coord)
        found.append(
            (0.0, 0.0) if length == 0.0 else (dx_coord / length, dy_coord / length)
        )
    return tuple(found)


def _make_contour(points: tuple[Point, ...], source: str) -> _Contour:
    samples = tuple(_resample(points, count) for count in CONTOUR_SCALES)
    return _Contour(
        points=points,
        samples=samples,
        sample_tangents=tuple(_tangents(item) for item in samples),
        length=_polyline_length(points),
        source=source,
    )


def _reverse_contour(contour: _Contour) -> _Contour:
    return _make_contour(tuple(reversed(contour.points)), contour.source)


def _nearest_vertex(
    points: tuple[Point, ...], target: Point, tolerance: float
) -> int | None:
    for index, point in enumerate(points):
        if math.hypot(point[0] - target[0], point[1] - target[1]) <= tolerance:
            return index
    return None


def _contour_for_edge(item: FragmentChords, edge: EdgeArc) -> _Contour:
    """Extract an edge path without inventing vertices or pixels.

    The forward ring path is the path emitted by ``edge_chord``. If an
    outline is absent or its vertices do not contain the chord endpoints,
    the two observed chord endpoints are used and the source says so.
    """
    chord = _endpoints(edge)
    if item.outline is None:
        return _make_contour(chord, "edge_endpoints_only")
    ring = tuple(item.outline)
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    tolerance = 1e-6 * max(1.0, _length(chord))
    start = _nearest_vertex(ring, chord[0], tolerance)
    end = _nearest_vertex(ring, chord[1], tolerance)
    if start is None or end is None or start == end or len(ring) < 2:
        return _make_contour(chord, "edge_endpoints_outline_unmatched")
    path = [ring[start]]
    current = start
    while current != end:
        current = (current + 1) % len(ring)
        path.append(ring[current])
        if len(path) > len(ring):
            return _make_contour(chord, "edge_endpoints_outline_unmatched")
    return _make_contour(tuple(path), "outline_arc_length")


def _build_contours(admitted: Sequence[FragmentChords]) -> _ContourPool:
    by_fragment: dict[uuid.UUID, dict[uuid.UUID, _Contour]] = {}
    limitations: set[str] = set()
    for item in admitted:
        edges: dict[uuid.UUID, _Contour] = {}
        for edge in item.edges:
            contour = _contour_for_edge(item, edge)
            edges[edge.id] = contour
            if contour.source != "outline_arc_length":
                limitations.add(contour.source)
        by_fragment[item.fragment.id] = edges
    return _ContourPool(
        by_fragment=by_fragment,
        limitations=tuple(sorted(limitations)),
    )


def _nearest_sample(point: Point, samples: tuple[Point, ...]) -> tuple[int, float]:
    best_index = 0
    best_distance = math.inf
    for index, candidate in enumerate(samples):
        distance = math.hypot(point[0] - candidate[0], point[1] - candidate[1])
        if distance < best_distance:
            best_index = index
            best_distance = distance
    return best_index, best_distance


def _rotate_vector(rotation: float, vector: Point) -> Point:
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    return (
        cosine * vector[0] - sine * vector[1],
        sine * vector[0] + cosine * vector[1],
    )


def _dot(left: Point, right: Point) -> float:
    return max(-1.0, min(1.0, left[0] * right[0] + left[1] * right[1]))


def _scale_residual(
    left: _Contour,
    right: _Contour,
    rotation: float,
    translation: Point,
    scale_index: int,
) -> tuple[float, float]:
    """Return symmetric sampled distance and tangent/normal disagreement."""
    left_samples = left.samples[scale_index]
    right_samples = right.samples[scale_index]
    moved = tuple(_map_point(rotation, translation, point) for point in left_samples)
    moved_tangents = tuple(
        _rotate_vector(rotation, tangent)
        for tangent in left.sample_tangents[scale_index]
    )
    right_tangents = right.sample_tangents[scale_index]
    distance_sum = 0.0
    normal_sum = 0.0
    for point, tangent in zip(moved, moved_tangents, strict=True):
        index, distance = _nearest_sample(point, right_samples)
        distance_sum += distance
        normal_sum += 1.0 - abs(_dot(tangent, right_tangents[index]))
    for index, point in enumerate(right_samples):
        nearest, distance = _nearest_sample(point, moved)
        distance_sum += distance
        normal_sum += 1.0 - abs(_dot(right_tangents[index], moved_tangents[nearest]))
    count = len(left_samples)
    normalization = max(left.length, right.length, 1e-9)
    return (
        distance_sum / (2.0 * count * normalization),
        normal_sum / (2.0 * count),
    )


def _multiscale_total(
    left: _Contour,
    right: _Contour,
    rotation: float,
    translation: Point,
) -> float:
    coverage = abs(left.length - right.length) / max(left.length, right.length, 1e-9)
    total = COVERAGE_WEIGHT * coverage
    for index, weight in enumerate(SCALE_WEIGHTS):
        distance, normal = _scale_residual(left, right, rotation, translation, index)
        total += weight * (
            distance / RESIDUAL_THRESHOLDS[index] + NORMAL_WEIGHT * normal
        )
    return total


def _physical_value(
    left: _Contour,
    right: _Contour,
    rotation: float,
    translation: Point,
) -> float:
    """Return a non-positive ranking feature, never a probability."""
    total = _multiscale_total(left, right, rotation, translation)
    value = -math.log1p(total / CALIBRATED_CANDIDATE_THRESHOLD)
    return _canonical(0.0 if abs(value) <= 1e-12 else value)


def _quantize_score(value: float) -> float:
    """Return a platform-stable decimal score for storage and content ids."""
    quantized = float(format(value, f".{SCORE_DECIMAL_PLACES}f"))
    return _canonical(0.0 if quantized == 0.0 else quantized)


def _stored_physical(
    left: FragmentChords, right: FragmentChords, s_raw: float
) -> float:
    """Return the stored score after optional uncertainty propagation."""
    if left.observation is None or right.observation is None:
        stored = s_raw
    else:
        relative = cited_relative_uncertainty((left.observation, right.observation))
        stored = propagate_physical_score(s_raw, relative)
    return _quantize_score(stored)


def _unit(translation: Point) -> Point:
    length = math.hypot(translation[0], translation[1])
    if length == 0.0:
        return (0.0, 0.0)
    return (translation[0] / length, translation[1] / length)


def _exterior_seats(
    left: Rectangle, right: Rectangle
) -> tuple[tuple[float, Point], ...]:
    """Exterior seats of the best-matched rectangle sides.

    A seat aligns one side of ``left`` with one directed side of ``right``.
    The penalty is that side pair's length gap plus the mean sample distance.
    Only seats of the minimum penalty whose rectangles do not overlap are
    returned.
    """
    found: list[tuple[float, float, float, Point]] = []
    best: float | None = None
    for side_a in _sides(left):
        for side_b in _sides(right):
            gap = _gap(side_a, side_b)
            for directed in (side_b, (side_b[1], side_b[0])):
                rotation, translation = _motion(side_a, directed)
                moved = tuple(
                    _map_point(rotation, translation, point)
                    for point in _samples(side_a)
                )
                penalty = gap + _mean_distance(moved, _samples(directed))
                thickness = _overlap_thickness(left, right, rotation, translation)
                if best is None or penalty < best:
                    best = penalty
                found.append((penalty, thickness, rotation, translation))
    if best is None:
        return ()
    return tuple(
        (rotation, translation)
        for penalty, thickness, rotation, translation in found
        if penalty <= best + 1e-9 and thickness <= _TOUCH_MM
    )


def _rectangle_center(rectangle: Rectangle) -> Point:
    return (
        sum(point[0] for point in rectangle) / 4.0,
        sum(point[1] for point in rectangle) / 4.0,
    )


def _flat_offset_y(chord: Chord, rectangle: Rectangle) -> float:
    """Return the flat's offset from the rectangle center toward ``+y``.

    ``+y`` is down. A flat stored on a clockwise outline walks away from the
    clipped corner, so a left-edge flat is shifted down and a right-edge flat
    is shifted up.
    """
    center = _rectangle_center(rectangle)
    return _midpoint(chord)[1] - center[1]


def _seat_polarity(offset_a: float, offset_b: float) -> float:
    """Return the sign applied to the overlapping flat's translation.

    Opposite offsets leave the reference unchanged. Agreeing offsets follow
    the corner rather than the stored walk: down keeps the opposed seat, and
    up reverses it.
    """
    if offset_a * offset_b <= 0.0:
        return 1.0
    if offset_a > 0.0:
        return 1.0
    return -1.0


def _opposed_seat(
    seats: tuple[tuple[float, Point], ...],
    chord_translation: Point,
    polarity: float,
) -> tuple[float, Point] | None:
    """Return an exterior seat opposed to the flat, corrected by ``polarity``.

    Seats that turn the fragment over are dropped when an unturned seat
    exists. The chord alignment of a long flat points through the fragment.
    The opposite unturned seat puts the contact on the other side of that
    alignment. ``polarity`` is ``-1`` when both flats are shifted up, so a
    right-edge flat seats the shared cut instead of the outer borders.
    """
    if not seats:
        return None
    nearest = min(abs(rotation) for rotation, _translation in seats)
    unturned = tuple(seat for seat in seats if abs(abs(seat[0]) - nearest) <= 1e-3)
    direction_scale = _unit(chord_translation)
    reference = (polarity * direction_scale[0], polarity * direction_scale[1])

    def sort_key(seat: tuple[float, Point]) -> tuple[float, float, float]:
        _rotation, translation = seat
        direction = _unit(translation)
        dot = direction[0] * reference[0] + direction[1] * reference[1]
        return (dot, translation[0], translation[1])

    return min(unturned, key=sort_key)


def _pair_key(join: JoinHypothesis) -> tuple[uuid.UUID, uuid.UUID]:
    """The unordered fragment pair a join cites, ordered by id string."""
    first, second = sorted((str(join.fragment_a_id), str(join.fragment_b_id)))
    return (uuid.UUID(first), uuid.UUID(second))


def _check_pair_cap(joins: tuple[JoinHypothesis, ...], cap: int) -> None:
    """Refuse a stored set where one fragment pair exceeds the cap."""
    counts: dict[tuple[uuid.UUID, uuid.UUID], int] = {}
    for join in joins:
        key = _pair_key(join)
        counts[key] = counts.get(key, 0) + 1
        if counts[key] > cap:
            raise ValueError("A fragment pair stores more than the candidate cap.")


def _cap_candidates(
    joins: tuple[JoinHypothesis, ...],
    transforms: tuple[RigidTransform, ...],
    cap: int,
) -> tuple[tuple[JoinHypothesis, ...], tuple[RigidTransform, ...]]:
    """Keep at most ``cap`` candidates per fragment pair.

    The order inside one pair is the existing v4 order: a higher physical
    score first, then the content-derived join id ascending bytewise. Scores
    and poses are not changed. Pairs are independent.
    """
    by_pair: dict[tuple[uuid.UUID, uuid.UUID], list[int]] = {}
    for index, join in enumerate(joins):
        by_pair.setdefault(_pair_key(join), []).append(index)
    kept: list[int] = []
    for key in sorted(by_pair):
        indices = by_pair[key]
        indices.sort(
            key=lambda index: (
                -float(joins[index].scores[0].value),
                joins[index].id.bytes,
            )
        )
        kept.extend(indices[:cap])
    kept.sort()
    return (
        tuple(joins[index] for index in kept),
        tuple(transforms[index] for index in kept),
    )


def _candidates(
    admitted: Sequence[FragmentChords],
    envelope: ProvenanceEnvelope,
    contours: _ContourPool,
) -> tuple[tuple[JoinHypothesis, ...], tuple[RigidTransform, ...]]:
    run_id = content_id(run_id_inputs(envelope, "completed", None))
    rectangles = {item.fragment.id: _rectangle(item.outline) for item in admitted}
    joins: list[JoinHypothesis] = []
    transforms: list[RigidTransform] = []
    for index, left in enumerate(admitted):
        for right in admitted[index + 1 :]:
            rect_a = rectangles[left.fragment.id]
            rect_b = rectangles[right.fragment.id]
            seats = (
                _exterior_seats(rect_a, rect_b)
                if rect_a is not None and rect_b is not None
                else ()
            )
            for edge_a in sorted(left.edges, key=_edge_sort_key):
                chord_a = _endpoints(edge_a)
                contour_a = contours.by_fragment[left.fragment.id][edge_a.id]
                for edge_b in sorted(right.edges, key=_edge_sort_key):
                    forward = _endpoints(edge_b)
                    contour_b = contours.by_fragment[right.fragment.id][edge_b.id]
                    reversed_b = _reverse_contour(contour_b)
                    pairings = (forward, (forward[1], forward[0]))
                    motions = tuple(_motion(chord_a, chord_b) for chord_b in pairings)
                    thicknesses = tuple(
                        _overlap_thickness(rect_a, rect_b, rotation, translation)
                        for rotation, translation in motions
                    )
                    seated = min(
                        range(len(pairings)),
                        key=lambda item: (thicknesses[item], item),
                    )
                    polarity = (
                        _seat_polarity(
                            _flat_offset_y(chord_a, rect_a),
                            _flat_offset_y(forward, rect_b),
                        )
                        if rect_a is not None and rect_b is not None
                        else 1.0
                    )
                    for pairing_index, _chord_b in enumerate(pairings):
                        rotation, translation = motions[pairing_index]
                        thickness = thicknesses[pairing_index]
                        if pairing_index == seated and thickness > _TOUCH_MM and seats:
                            opposed = _opposed_seat(seats, translation, polarity)
                            if opposed is not None:
                                rotation, translation = opposed
                        transform = _transform(
                            left.frame,
                            right.frame,
                            rotation,
                            translation,
                            envelope.id,
                        )
                        oriented_b = contour_b if pairing_index == 0 else reversed_b
                        raw = _physical_value(
                            contour_a, oriented_b, rotation, translation
                        )
                        score = Score(
                            value=_stored_physical(left, right, raw),
                            run_id=run_id,
                            channel="physical",
                            hypothesis_type="join",
                        )
                        join = JoinHypothesis.create(
                            run_id=run_id,
                            fragment_a_id=left.fragment.id,
                            edge_a_id=edge_a.id,
                            fragment_b_id=right.fragment.id,
                            edge_b_id=edge_b.id,
                            transform_id=transform.id,
                            scores=(score,),
                            provenance_id=envelope.id,
                        )
                        transforms.append(transform)
                        joins.append(join)
    return tuple(joins), tuple(transforms)
