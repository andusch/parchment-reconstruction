"""Synthetic millimetre chords and in-memory fragment admissions."""

import inspect
import json
import math
import uuid
from pathlib import Path

import pytest

from prw.frames import CoordinateFrame
from prw.identity import ABSENT, content_id, hash_value
from prw.joins import EdgeArc
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.pairwise_join import (
    ALGORITHM_NAME,
    ALGORITHM_VERSION,
    POSE_NAME,
    SCORE_NAME,
    FailedPairwiseJoin,
    FragmentChords,
    PairwiseJoinLog,
    PairwiseJoins,
)
from prw.provenance import AlgorithmRun, ProvenanceEnvelope, run_id_inputs
from prw.scale import CalibrationObservation, CalibrationTransform

_RECORDED = "2020-01-01T00:00:00Z"
_CODE = "abc123"
type Point = tuple[float, float]
type Chord = tuple[Point, Point]


def _edge_envelope(digest: bytes, *, decoder_version: str = "1") -> ProvenanceEnvelope:
    return ProvenanceEnvelope.create(
        source_hashes=(hash_value(digest),),
        parameters={"descriptor": "chord", "minimum_edge_length_mm": 0.0},
        algorithm_name="edge_chord",
        algorithm_version="1",
        code_version="edge123",
        decoder_name="tiff",
        decoder_version=decoder_version,
    )


def _fragment(project_id: uuid.UUID, label: str, status: str) -> Fragment:
    if status == "catalogued":
        return Fragment.catalogued(project_id=project_id, label=label)
    if status == "confirmed":
        return Fragment.create(project_id=project_id, label=label).confirm()
    if status == "detected":
        return Fragment.create(project_id=project_id, label=label)
    raise AssertionError(status)


def _span(chord: Chord) -> tuple[Point, ...]:
    start, end = chord
    return (
        start,
        end,
        (start[0] + end[1] - start[1], start[1] + start[0] - end[0]),
    )


def _frame(fragment: Fragment, polygon: tuple[Point, ...]) -> CoordinateFrame:
    return CoordinateFrame.fragment_local_mm(
        owner_id=fragment.id,
        establishing_outline_revision_id=uuid.uuid4(),
        polygon=polygon,
    )


def _edge(
    fragment: Fragment,
    frame: CoordinateFrame,
    envelope: ProvenanceEnvelope,
    chord: Chord,
) -> EdgeArc:
    outline_run = AlgorithmRun.create(
        envelope, status="completed", started_at=_RECORDED
    )
    outline = FragmentOutlineRevision.create(
        fragment_id=fragment.id,
        frame_id=frame.id,
        polygon=(chord[0], chord[1], (chord[0][0], chord[1][1] + 1.0)),
        run_id=outline_run.id,
        provenance_id=envelope.id,
    )
    edge_run = AlgorithmRun.create(envelope, status="completed", started_at=_RECORDED)
    return EdgeArc.create(
        outline_revision_id=outline.id,
        frame=frame,
        geometry=chord,
        run_id=edge_run.id,
        provenance_id=envelope.id,
    )


def _calibration(
    frame: CoordinateFrame,
) -> tuple[CalibrationObservation, CalibrationTransform]:
    source_id = uuid.uuid4()
    pixels = CoordinateFrame.source_pixels(owner_id=source_id)
    transform = CalibrationTransform.create(
        source_image_id=source_id,
        from_frame_id=pixels.id,
        to_frame_id=frame.id,
        translation_x=0.0,
        translation_y=0.0,
        uniform_scale=10.0,
        producer="human",
    )
    observation = CalibrationObservation.create(
        source_image_id=source_id,
        producer="human",
        pixels_per_mm=10.0,
        uncertainty=0.1,
        frame_id=pixels.id,
        transform_id=transform.id,
        provenance_id=None,
    )
    return observation, transform


def _chords(
    fragment: Fragment,
    envelope: ProvenanceEnvelope,
    chords: tuple[Chord, ...],
    *,
    calibrate: bool,
    frame: CoordinateFrame | None = None,
) -> FragmentChords:
    polygon = _span(chords[0]) if chords else ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
    local = frame if frame is not None else _frame(fragment, polygon)
    edges = (
        tuple(_edge(fragment, local, envelope, chord) for chord in chords)
        if local.kind == "fragment_local_mm"
        else ()
    )
    observation: CalibrationObservation | None = None
    transform: CalibrationTransform | None = None
    if calibrate:
        if local.kind != "fragment_local_mm":
            raise AssertionError("Calibration cites a millimetre frame.")
        observation, transform = _calibration(local)
    return FragmentChords(
        fragment=fragment,
        frame=local,
        edges=edges,
        envelope=envelope,
        observation=observation,
        transform=transform,
    )


def _propose(
    log: PairwiseJoinLog,
    pool: tuple[FragmentChords, ...],
) -> PairwiseJoins | FailedPairwiseJoin:
    return log.propose(pool, code_version=_CODE, recorded_at=_RECORDED)


def _apply(rotation: float, translation: Point, point: Point) -> Point:
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    return (
        cosine * point[0] - sine * point[1] + translation[0],
        sine * point[0] + cosine * point[1] + translation[1],
    )


def _close(left: Point, right: Point) -> bool:
    return math.isclose(left[0], right[0]) and math.isclose(left[1], right[1])


def test_detected_fragment_is_unpaired_and_one_pair_stays_one_pair() -> None:
    project_id = uuid.uuid4()
    catalogued = _fragment(project_id, "piece-a", "catalogued")
    confirmed = _fragment(project_id, "piece-b", "confirmed")
    detected = _fragment(project_id, "piece-c", "detected")
    left = _chords(
        catalogued,
        _edge_envelope(b"source-a"),
        (((0.0, 0.0), (4.0, 0.0)), ((0.0, 0.0), (0.0, 1.0))),
        calibrate=True,
    )
    right = _chords(
        confirmed,
        _edge_envelope(b"source-b"),
        (((1.0, 1.0), (1.0, 3.0)),),
        calibrate=True,
    )
    skipped = _chords(
        detected,
        _edge_envelope(b"source-c"),
        (((0.0, 0.0), (9.0, 0.0)),),
        calibrate=False,
    )
    result = _propose(PairwiseJoinLog(), (left, right, skipped))
    assert isinstance(result, PairwiseJoins)
    admitted = {catalogued.id, confirmed.id}
    assert len(result.joins) == 4
    for join in result.joins:
        assert {join.fragment_a_id, join.fragment_b_id} == admitted
        assert join.fragment_a_id != join.fragment_b_id
        assert join.edge_a_id != skipped.edges[0].id
        assert join.edge_b_id != skipped.edges[0].id
    lesser = min(admitted, key=str)
    assert {join.fragment_a_id for join in result.joins} == {lesser}


def test_single_admitted_fragment_completes_with_no_joins() -> None:
    project_id = uuid.uuid4()
    fragment = _fragment(project_id, "only", "catalogued")
    detected = _fragment(project_id, "skip", "detected")
    alone = _chords(
        fragment,
        _edge_envelope(b"only-source"),
        (((0.0, 0.0), (2.0, 0.0)),),
        calibrate=True,
    )
    skipped = _chords(
        detected,
        _edge_envelope(b"skip-source"),
        (((0.0, 0.0), (2.0, 0.0)),),
        calibrate=False,
    )
    log = PairwiseJoinLog()
    result = _propose(log, (alone, skipped))
    assert isinstance(result, PairwiseJoins)
    assert result.joins == ()
    assert result.transforms == ()
    assert result.proposed == ()
    assert result.run.status == "completed"
    assert result.run.attempt_id is None
    assert result.run.join_ids == ()
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["candidate_count"] == 0
    assert blob["contour_evidence"] == "not_computed"
    assert blob["edge_normal_evidence"] == "not_computed"
    assert log.joins == ()
    repeated = _propose(log, (alone,))
    assert repeated is result


def test_one_edge_pair_yields_two_poses_and_one_multiscale_score() -> None:
    project_id = uuid.uuid4()
    first = _fragment(project_id, "alpha", "catalogued")
    second = _fragment(project_id, "beta", "confirmed")
    chord_a: Chord = ((0.0, 0.0), (4.0, 0.0))
    chord_b: Chord = ((0.0, 0.0), (0.0, 2.0))
    left = _chords(first, _edge_envelope(b"alpha"), (chord_a,), calibrate=True)
    right = _chords(second, _edge_envelope(b"beta"), (chord_b,), calibrate=True)
    lesser_fragment = min((first, second), key=lambda item: str(item.id))
    greater_fragment = max((first, second), key=lambda item: str(item.id))
    by_fragment = {left.fragment.id: left, right.fragment.id: right}
    fragment_a = by_fragment[lesser_fragment.id]
    fragment_b = by_fragment[greater_fragment.id]
    log = PairwiseJoinLog()
    result = _propose(log, (right, left))
    assert isinstance(result, PairwiseJoins)
    assert len(result.joins) == 2
    assert result.run.join_ids == tuple(join.id for join in result.joins)
    assert [event.status for event in result.proposed] == ["proposed", "proposed"]
    scores = [join.scores[0] for join in result.joins]
    assert scores[0].value < 0.0
    assert math.isclose(scores[0].value, scores[1].value, rel_tol=1e-12, abs_tol=1e-12)
    assert scores[0].channel == "physical"
    assert scores[0].hypothesis_type == "join"
    assert scores[0].run_id == result.run.id
    stored_a = fragment_a.edges[0].geometry
    stored_b = fragment_b.edges[0].geometry
    assert isinstance(stored_a, tuple) and isinstance(stored_b, tuple)
    directions = (stored_b, (stored_b[1], stored_b[0]))
    for join, transform, direction in zip(
        result.joins, result.transforms, directions, strict=True
    ):
        assert join.fragment_a_id == lesser_fragment.id
        assert join.fragment_b_id == greater_fragment.id
        assert join.edge_a_id == fragment_a.edges[0].id
        assert join.edge_b_id == fragment_b.edges[0].id
        assert transform.from_frame_id == fragment_a.frame.id
        assert transform.to_frame_id == fragment_b.frame.id
        midpoint_a = (
            (stored_a[0][0] + stored_a[1][0]) / 2.0,
            (stored_a[0][1] + stored_a[1][1]) / 2.0,
        )
        midpoint_b = (
            (direction[0][0] + direction[1][0]) / 2.0,
            (direction[0][1] + direction[1][1]) / 2.0,
        )
        mapped = _apply(
            transform.rotation_radians,
            (transform.translation_x, transform.translation_y),
            midpoint_a,
        )
        assert _close(mapped, midpoint_b)
        mapped_end = _apply(
            transform.rotation_radians,
            (transform.translation_x, transform.translation_y),
            stored_a[1],
        )
        mapped_start = _apply(
            transform.rotation_radians,
            (transform.translation_x, transform.translation_y),
            stored_a[0],
        )
        mapped_direction = (
            mapped_end[0] - mapped_start[0],
            mapped_end[1] - mapped_start[1],
        )
        chosen = (
            direction[1][0] - direction[0][0],
            direction[1][1] - direction[0][1],
        )
        assert math.isclose(
            math.atan2(mapped_direction[1], mapped_direction[0]),
            math.atan2(chosen[1], chosen[0]),
            abs_tol=1e-9,
        )
    assert result.transforms[0].id != result.transforms[1].id
    assert result.joins[0].id != result.joins[1].id
    content = result.run.provenance.content_mapping()
    assert result.run.provenance.algorithm_name == ALGORITHM_NAME
    assert result.run.provenance.algorithm_version == ALGORITHM_VERSION
    parsed = json.loads(content["parameter_blob"])
    assert parsed["score"] == SCORE_NAME
    assert parsed["seat"] == POSE_NAME
    assert parsed["contour_scales"] == [4, 8, 16]
    assert parsed["pose_samples"] == 8
    assert parsed["candidate_policy"] == "retain_all_candidates"
    assert parsed["score_uses_rectangle"] is False
    assert parsed["score_uses_chord_gap"] is False
    assert content["parameter_hash"] == hash_value(content["parameter_blob"].encode())
    assert content["parameter_hash"].startswith("sha256:")
    assert content["model_hash"] == ABSENT
    assert "random_seed" not in content
    assert content["code_version"] == _CODE
    assert content["decoder_name"] == "tiff"
    assert content["decoder_version"] == "1"
    assert content["source_hashes"] == tuple(
        sorted(
            {
                *left.envelope.source_hashes,
                *right.envelope.source_hashes,
            }
        )
    )
    repeated = _propose(log, (left, right))
    assert repeated is result
    fresh = _propose(PairwiseJoinLog(), (left, right))
    assert isinstance(fresh, PairwiseJoins)
    assert fresh.run.id == result.run.id
    assert [join.id for join in fresh.joins] == [join.id for join in result.joins]


def test_score_quantization_stabilizes_cross_platform_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import prw.pairwise_join as pairwise_join

    project_id = uuid.uuid4()
    first = _fragment(project_id, "alpha", "catalogued")
    second = _fragment(project_id, "beta", "confirmed")
    left = _pixel_chords(first, _edge_envelope(b"alpha"), ((0.0, 0.0), (4.0, 0.0)))
    right = _pixel_chords(second, _edge_envelope(b"beta"), ((0.0, 0.0), (0.0, 2.0)))
    values = iter(
        (
            -0.2147841826071417,
            -4.508642167985443,
            -0.21478418260714166,
            -4.508642167985444,
        )
    )

    def simulated(*_args: object, **_kwargs: object) -> float:
        return next(values)

    monkeypatch.setattr(pairwise_join, "_physical_value", simulated)
    first_run = _propose(PairwiseJoinLog(), (left, right))
    second_run = _propose(PairwiseJoinLog(), (left, right))
    assert isinstance(first_run, PairwiseJoins)
    assert isinstance(second_run, PairwiseJoins)
    expected = [-0.214784182607, -4.508642167985]
    assert [join.scores[0].value for join in first_run.joins] == expected
    assert [join.scores[0].value for join in second_run.joins] == expected
    assert [join.id for join in first_run.joins] == [
        join.id for join in second_run.joins
    ]
    assert first_run.run.id == second_run.run.id
    blob = json.loads(first_run.run.provenance.parameter_blob)
    assert blob["score_quantization"] == "decimal_places_12"
    assert first_run.run.provenance.algorithm_version == ALGORITHM_VERSION == "4"


def test_missing_calibration_or_pixel_frame_fails_under_its_own_id() -> None:
    project_id = uuid.uuid4()
    first = _fragment(project_id, "alpha", "catalogued")
    second = _fragment(project_id, "beta", "confirmed")
    chord: Chord = ((0.0, 0.0), (3.0, 0.0))
    ready = _chords(first, _edge_envelope(b"alpha"), (chord,), calibrate=True)
    missing = _chords(second, _edge_envelope(b"beta"), (chord,), calibrate=False)
    log = PairwiseJoinLog()
    failed = _propose(log, (ready, missing))
    assert isinstance(failed, FailedPairwiseJoin)
    assert failed.run.status == "failed"
    assert failed.run.attempt_id is not None
    assert failed.run.join_ids == ()
    assert log.joins == ()
    blob = json.loads(failed.run.provenance.parameter_blob)
    assert blob["candidate_count"] == 2
    assert blob["contour_evidence"] == "not_computed"
    assert blob["edge_normal_evidence"] == "not_computed"
    assert blob["evidence_limitations"] == ["contour_analysis_not_run"]
    completed_same_inputs = content_id(
        run_id_inputs(failed.run.provenance, "completed", None)
    )
    assert failed.run.id != completed_same_inputs
    restored = _chords(second, missing.envelope, (chord,), calibrate=True)
    # The restored edges are new rows, so this is a later millimetre run.
    completed = _propose(PairwiseJoinLog(), (ready, restored))
    assert isinstance(completed, PairwiseJoins)
    assert completed.run.id != failed.run.id
    assert completed.transforms
    pixels = CoordinateFrame.source_pixels(owner_id=uuid.uuid4())
    pixel_pool = (
        ready,
        FragmentChords(
            fragment=second,
            frame=pixels,
            edges=missing.edges,
            envelope=missing.envelope,
        ),
    )
    pixel_failed = _propose(PairwiseJoinLog(), pixel_pool)
    assert isinstance(pixel_failed, FailedPairwiseJoin)
    assert pixel_failed.run.attempt_id is not None
    assert pixel_failed.run.join_ids == ()
    later = _propose(PairwiseJoinLog(), (ready, restored))
    assert isinstance(later, PairwiseJoins)
    assert pixel_failed.run.id != later.run.id


def test_same_inputs_keep_the_join_ids_and_a_long_residual_stays_proposed() -> None:
    project_id = uuid.uuid4()
    first = _fragment(project_id, "alpha", "catalogued")
    second = _fragment(project_id, "beta", "catalogued")
    left = _chords(
        first,
        _edge_envelope(b"alpha"),
        (((0.0, 0.0), (1.0, 0.0)),),
        calibrate=True,
    )
    right = _chords(
        second,
        _edge_envelope(b"beta"),
        (((0.0, 0.0), (100.0, 0.0)),),
        calibrate=True,
    )
    first_run = _propose(PairwiseJoinLog(), (left, right))
    second_run = _propose(PairwiseJoinLog(), (right, left))
    assert isinstance(first_run, PairwiseJoins)
    assert isinstance(second_run, PairwiseJoins)
    assert first_run.run.id == second_run.run.id
    assert [join.id for join in first_run.joins] == [
        join.id for join in second_run.joins
    ]
    scores = [join.scores[0].value for join in first_run.joins]
    assert len(scores) == 2
    assert all(score < 0.0 for score in scores)
    assert [event.status for event in first_run.proposed] == ["proposed", "proposed"]
    blob = json.loads(first_run.run.provenance.parameter_blob)
    assert blob["candidate_count"] == 2
    assert blob["candidate_policy"] == "retain_all_candidates"


def test_differing_decoders_fail_the_run() -> None:
    project_id = uuid.uuid4()
    first = _fragment(project_id, "alpha", "catalogued")
    second = _fragment(project_id, "beta", "confirmed")
    chord: Chord = ((0.0, 0.0), (2.0, 0.0))
    left = _chords(first, _edge_envelope(b"alpha"), (chord,), calibrate=True)
    right = _chords(
        second,
        _edge_envelope(b"beta", decoder_version="2"),
        (chord,),
        calibrate=True,
    )
    failed = _propose(PairwiseJoinLog(), (left, right))
    assert isinstance(failed, FailedPairwiseJoin)
    assert failed.run.join_ids == ()
    assert failed.run.attempt_id is not None


def test_module_does_not_reference_labels_json() -> None:
    import prw.pairwise_join as pairwise_join

    source = Path(inspect.getfile(pairwise_join)).read_text(encoding="utf-8")
    assert "labels.json" not in source


def test_chord_only_limitation_is_recorded_and_rectangle_is_not_scored() -> None:
    project_id = uuid.uuid4()
    shared = _fragment(project_id, "shared", "catalogued")
    mate = _fragment(project_id, "mate", "confirmed")
    other = _fragment(project_id, "other", "catalogued")
    chord: Chord = ((0.0, 0.0), (2.0, 0.0))
    wide = ((0.0, 0.0), (10.0, 0.0), (10.0, 4.0), (0.0, 4.0))
    same_width = ((0.0, 0.0), (10.0, 0.0), (10.0, 6.0), (0.0, 6.0))
    different = ((0.0, 0.0), (7.0, 0.0), (7.0, 3.0), (0.0, 3.0))
    left = _chords(shared, _edge_envelope(b"shared"), (chord,), calibrate=True)
    matched = _chords(mate, _edge_envelope(b"mate"), (chord,), calibrate=True)
    unmatched = _chords(other, _edge_envelope(b"other"), (chord,), calibrate=True)
    left = FragmentChords(
        fragment=left.fragment,
        frame=left.frame,
        edges=left.edges,
        envelope=left.envelope,
        observation=left.observation,
        transform=left.transform,
        outline=wide,
    )
    matched = FragmentChords(
        fragment=matched.fragment,
        frame=matched.frame,
        edges=matched.edges,
        envelope=matched.envelope,
        observation=matched.observation,
        transform=matched.transform,
        outline=same_width,
    )
    unmatched = FragmentChords(
        fragment=unmatched.fragment,
        frame=unmatched.frame,
        edges=unmatched.edges,
        envelope=unmatched.envelope,
        observation=unmatched.observation,
        transform=unmatched.transform,
        outline=different,
    )
    shared_run = _propose(PairwiseJoinLog(), (left, matched))
    other_run = _propose(PairwiseJoinLog(), (left, unmatched))
    assert isinstance(shared_run, PairwiseJoins)
    assert isinstance(other_run, PairwiseJoins)
    assert len(shared_run.joins) == len(other_run.joins) == 2
    assert all(
        join.scores[0].value <= 0.0 for join in (*shared_run.joins, *other_run.joins)
    )
    blob = json.loads(shared_run.run.provenance.parameter_blob)
    assert blob["score"] == SCORE_NAME
    assert blob["seat"] == POSE_NAME
    assert blob["pose_samples"] == 8
    assert blob["contour_scales"] == [4, 8, 16]
    assert blob["score_uses_rectangle"] is False
    assert blob["score_uses_chord_gap"] is False
    assert blob["evidence_limitations"] == ["edge_endpoints_outline_unmatched"]
    assert len(blob["outline_ids"]) == 2


def test_an_overlapping_flat_keeps_the_opposed_exterior_seat_pose() -> None:
    project_id = uuid.uuid4()
    first = _fragment(project_id, "left", "catalogued")
    second = _fragment(project_id, "right", "confirmed")
    # The chord is a short run through the middle, not a rectangle side.
    # Both endpoint pairings leave the rectangles overlapping.
    chord: Chord = ((14.0, 10.0), (16.0, 10.0))
    other: Chord = ((26.0, 10.0), (28.0, 10.0))
    outline = ((0.0, 0.0), (30.0, 0.0), (30.0, 20.0), (0.0, 20.0))
    left = _chords(first, _edge_envelope(b"left-flat"), (chord,), calibrate=True)
    right = _chords(second, _edge_envelope(b"right-flat"), (other,), calibrate=True)
    left = FragmentChords(
        fragment=left.fragment,
        frame=left.frame,
        edges=left.edges,
        envelope=left.envelope,
        observation=left.observation,
        transform=left.transform,
        outline=outline,
    )
    right = FragmentChords(
        fragment=right.fragment,
        frame=right.frame,
        edges=right.edges,
        envelope=right.envelope,
        observation=right.observation,
        transform=right.transform,
        outline=outline,
    )
    result = _propose(PairwiseJoinLog(), (left, right))
    assert isinstance(result, PairwiseJoins)
    assert len(result.joins) == len(result.transforms) == 2
    assert all(join.scores[0].value <= 0.0 for join in result.joins)
    exterior_seats = [
        transform
        for transform in result.transforms
        if abs(transform.translation_x) > 20.0
        and math.isclose(transform.translation_y, 0.0, abs_tol=1e-9)
        and (
            math.isclose(transform.rotation_radians, 0.0, abs_tol=1e-9)
            or math.isclose(abs(transform.rotation_radians), math.pi, abs_tol=1e-9)
        )
    ]
    assert len(exterior_seats) == 1
    # Rectangle geometry still supplies this compatibility pose. The
    # multiscale contour score ranks both retained poses independently.


def _centered_rectangle(width: float, height: float) -> tuple[Point, ...]:
    half_width = width / 2.0
    half_height = height / 2.0
    return (
        (-half_width, -half_height),
        (half_width, -half_height),
        (half_width, half_height),
        (-half_width, half_height),
    )


def _lesser_bottom_on_greater_top(chord: Chord) -> float:
    """Return the seated translation along ``+y`` from the lesser id.

    Both rectangles share the flat. Heights differ by one millimetre, so the
    best-matched sides are the equal short sides. ``+y`` is down. A negative
    value puts the lesser id's bottom against the other rectangle's top.
    """
    project_id = uuid.UUID("00000000-0000-0000-0000-0000000000aa")
    first = _fragment(project_id, "piece-a", "catalogued")
    second = _fragment(project_id, "piece-b", "confirmed")
    lesser, greater = sorted((first, second), key=lambda item: item.id)
    lesser_chords = _chords(
        lesser, _edge_envelope(b"bias-lesser"), (chord,), calibrate=True
    )
    greater_chords = _chords(
        greater, _edge_envelope(b"bias-greater"), (chord,), calibrate=True
    )
    lesser_chords = FragmentChords(
        fragment=lesser_chords.fragment,
        frame=lesser_chords.frame,
        edges=lesser_chords.edges,
        envelope=lesser_chords.envelope,
        observation=lesser_chords.observation,
        transform=lesser_chords.transform,
        outline=_centered_rectangle(44.0, 60.0),
    )
    greater_chords = FragmentChords(
        fragment=greater_chords.fragment,
        frame=greater_chords.frame,
        edges=greater_chords.edges,
        envelope=greater_chords.envelope,
        observation=greater_chords.observation,
        transform=greater_chords.transform,
        outline=_centered_rectangle(44.0, 59.0),
    )
    result = _propose(PairwiseJoinLog(), (lesser_chords, greater_chords))
    assert isinstance(result, PairwiseJoins)
    assert len(result.joins) == len(result.transforms) == 2
    join, transform = min(
        zip(result.joins, result.transforms, strict=True),
        key=lambda item: item[1].translation_y,
    )
    assert join.fragment_a_id == lesser.id
    assert math.isclose(transform.rotation_radians, 0.0, abs_tol=1e-6)
    return transform.translation_y


def test_agreeing_flats_seat_the_same_end_on_either_page_edge() -> None:
    # +y is down. A clockwise outline stores a left-edge flat pointing up and
    # a right-edge flat pointing down. Both flats are shifted toward that
    # corner. The seat keeps the lesser id's bottom against the other top on
    # either edge. Following the stored walk would reverse the right edge and
    # meet the outer borders instead.
    right_edge: Chord = ((16.0, -20.0), (16.0, -6.0))
    left_edge: Chord = ((-16.0, 20.0), (-16.0, 6.0))
    right_y = _lesser_bottom_on_greater_top(right_edge)
    left_y = _lesser_bottom_on_greater_top(left_edge)
    assert right_y < -40.0
    assert left_y < -40.0


def test_calibrated_score_applies_relative_scale_penalty() -> None:
    project_id = uuid.uuid4()
    first = _fragment(project_id, "alpha", "catalogued")
    second = _fragment(project_id, "beta", "confirmed")
    left = _chords(
        first,
        _edge_envelope(b"alpha"),
        (((0.0, 0.0), (4.0, 0.0)),),
        calibrate=True,
    )
    right = _chords(
        second,
        _edge_envelope(b"beta"),
        (((0.0, 0.0), (0.0, 2.0)),),
        calibrate=True,
    )
    result = _propose(PairwiseJoinLog(), (left, right))
    assert isinstance(result, PairwiseJoins)
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["uncertainty_propagation"] == "relative_scale_penalty"
    assert blob["r"] == 0.01
    assert len(blob["cited_calibration"]) == 2
    assert {row["pixels_per_mm"] for row in blob["cited_calibration"]} == {10.0}
    assert {row["uncertainty"] for row in blob["cited_calibration"]} == {0.1}
    calibrated_scores = [join.scores[0].value for join in result.joins]
    assert len(calibrated_scores) == 2
    assert all(score < 0.0 for score in calibrated_scores)
    assert result.run.provenance.algorithm_version == ALGORITHM_VERSION == "4"

    left_observation, left_transform = _calibration_with(left.frame, 10.0, 0.0)
    right_observation, right_transform = _calibration_with(right.frame, 10.0, 0.0)
    zero_left = FragmentChords(
        fragment=left.fragment,
        frame=left.frame,
        edges=left.edges,
        envelope=left.envelope,
        observation=left_observation,
        transform=left_transform,
        outline=left.outline,
    )
    zero_right = FragmentChords(
        fragment=right.fragment,
        frame=right.frame,
        edges=right.edges,
        envelope=right.envelope,
        observation=right_observation,
        transform=right_transform,
        outline=right.outline,
    )
    zero_result = _propose(PairwiseJoinLog(), (zero_left, zero_right))
    assert isinstance(zero_result, PairwiseJoins)
    raw_scores = [join.scores[0].value for join in zero_result.joins]
    for calibrated, raw in zip(calibrated_scores, raw_scores, strict=True):
        assert math.isclose(calibrated, raw * 1.01, rel_tol=1e-12, abs_tol=1e-12)


def test_zero_uncertainty_and_pixel_rank_keep_the_raw_contour_score() -> None:
    project_id = uuid.uuid4()
    first = _fragment(project_id, "alpha", "catalogued")
    second = _fragment(project_id, "beta", "confirmed")
    left = _chords(
        first,
        _edge_envelope(b"alpha"),
        (((0.0, 0.0), (4.0, 0.0)),),
        calibrate=True,
    )
    right = _chords(
        second,
        _edge_envelope(b"beta"),
        (((0.0, 0.0), (0.0, 2.0)),),
        calibrate=True,
    )
    left_observation, left_transform = _calibration_with(left.frame, 10.0, 0.0)
    right_observation, right_transform = _calibration_with(right.frame, 10.0, 0.0)
    left = FragmentChords(
        fragment=left.fragment,
        frame=left.frame,
        edges=left.edges,
        envelope=left.envelope,
        observation=left_observation,
        transform=left_transform,
    )
    right = FragmentChords(
        fragment=right.fragment,
        frame=right.frame,
        edges=right.edges,
        envelope=right.envelope,
        observation=right_observation,
        transform=right_transform,
    )
    result = _propose(PairwiseJoinLog(), (left, right))
    assert isinstance(result, PairwiseJoins)
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["r"] == 0.0
    raw_scores = [join.scores[0].value for join in result.joins]
    assert len(raw_scores) == 2
    assert all(score < 0.0 for score in raw_scores)

    pixel_result = _propose(
        PairwiseJoinLog(),
        (
            _pixel_chords(first, _edge_envelope(b"alpha"), ((0.0, 0.0), (4.0, 0.0))),
            _pixel_chords(second, _edge_envelope(b"beta"), ((0.0, 0.0), (0.0, 2.0))),
        ),
    )
    assert isinstance(pixel_result, PairwiseJoins)
    pixel_scores = [join.scores[0].value for join in pixel_result.joins]
    for pixel, raw in zip(pixel_scores, raw_scores, strict=True):
        assert math.isclose(pixel, raw, rel_tol=1e-12, abs_tol=1e-12)


def test_pixel_rank_leaves_the_pixel_score_unchanged() -> None:
    project_id = uuid.uuid4()
    first = _fragment(project_id, "alpha", "catalogued")
    second = _fragment(project_id, "beta", "confirmed")
    left = _pixel_chords(first, _edge_envelope(b"alpha"), ((0.0, 0.0), (4.0, 0.0)))
    right = _pixel_chords(second, _edge_envelope(b"beta"), ((0.0, 0.0), (0.0, 2.0)))
    result = _propose(PairwiseJoinLog(), (left, right))
    assert isinstance(result, PairwiseJoins)
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["length_unit"] == "px"
    assert "uncertainty_propagation" not in blob
    assert "r" not in blob
    scores = [join.scores[0].value for join in result.joins]
    assert len(scores) == 2
    assert all(score < 0.0 for score in scores)
    assert math.isclose(scores[0], scores[1], rel_tol=1e-12, abs_tol=1e-12)
    assert result.run.provenance.algorithm_version == ALGORITHM_VERSION == "4"


def _calibration_with(
    frame: CoordinateFrame,
    pixels_per_mm: float,
    uncertainty: float,
) -> tuple[CalibrationObservation, CalibrationTransform]:
    source_id = uuid.uuid4()
    pixels = CoordinateFrame.source_pixels(owner_id=source_id)
    transform = CalibrationTransform.create(
        source_image_id=source_id,
        from_frame_id=pixels.id,
        to_frame_id=frame.id,
        translation_x=0.0,
        translation_y=0.0,
        uniform_scale=pixels_per_mm,
        producer="human",
    )
    observation = CalibrationObservation.create(
        source_image_id=source_id,
        producer="human",
        pixels_per_mm=pixels_per_mm,
        uncertainty=uncertainty,
        frame_id=pixels.id,
        transform_id=transform.id,
        provenance_id=None,
    )
    return observation, transform


def _pixel_chords(
    fragment: Fragment,
    envelope: ProvenanceEnvelope,
    chord: Chord,
) -> FragmentChords:
    frame = CoordinateFrame.source_pixels(owner_id=uuid.uuid4())
    outline_run = AlgorithmRun.create(
        envelope, status="completed", started_at=_RECORDED
    )
    outline = FragmentOutlineRevision.create(
        fragment_id=fragment.id,
        frame_id=frame.id,
        polygon=(chord[0], chord[1], (chord[0][0], chord[1][1] + 1.0)),
        run_id=outline_run.id,
        provenance_id=envelope.id,
    )
    edge_run = AlgorithmRun.create(envelope, status="completed", started_at=_RECORDED)
    edge = EdgeArc.create(
        outline_revision_id=outline.id,
        frame=frame,
        geometry=chord,
        run_id=edge_run.id,
        provenance_id=envelope.id,
    )
    return FragmentChords(
        fragment=fragment,
        frame=frame,
        edges=(edge,),
        envelope=envelope,
    )
