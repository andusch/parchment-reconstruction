"""Version 3 search: performance, pruning, differential equivalence, failure.

These tests prove the component-decomposed depth-first branch-and-bound
replaces the version 2 exhaustive subset enumeration without changing the
top-N result. The differential test keeps a test-local copy of the version
2 enumerator as the reference. The performance test uses 25 to 30 admitted
joins, where version 2 materializes 2^25 to 2^30 subsets and cannot finish.
"""

import itertools
import json
import time
import uuid

import pytest

from prw.assembly_search import (
    SEARCH_NODE_BUDGET,
    AssemblySearch,
    AssemblySearchLog,
    FailedAssemblySearch,
    FragmentOutline,
    _assembly,
    _overlaps,
    _place_subset,
    _polygons,
    _shift,
)
from prw.frames import CoordinateFrame, PageFrame
from prw.identity import hash_value
from prw.joins import JoinHypothesis, RigidTransform
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.provenance import (
    AlgorithmRun,
    ProvenanceEnvelope,
    Score,
    StatusStream,
)
from prw.scale import CalibrationObservation, CalibrationTransform

_RECORDED = "2020-01-01T00:00:00Z"
_LATER = "2020-01-01T00:00:01Z"
_RECT = ((0.0, 0.0), (2.0, 0.0), (2.0, 1.0), (0.0, 1.0))


def _envelope() -> ProvenanceEnvelope:
    return ProvenanceEnvelope.create(
        source_hashes=(hash_value(b"synthetic-source"),),
        parameters={"clearance": 0.2},
        algorithm_name="pairwise_rigid_join",
        algorithm_version="1",
        code_version="join123",
        decoder_name="tiff",
        decoder_version="1",
    )


def _run(envelope: ProvenanceEnvelope) -> AlgorithmRun:
    return AlgorithmRun.create(envelope, status="completed", started_at=_RECORDED)


def _outline(
    fragment: Fragment,
    envelope: ProvenanceEnvelope,
    polygon: tuple[tuple[float, float], ...] = _RECT,
) -> FragmentOutline:
    run = _run(envelope)
    frame = CoordinateFrame.fragment_local_mm(
        owner_id=fragment.id,
        establishing_outline_revision_id=uuid.uuid4(),
        polygon=polygon,
    )
    outline = FragmentOutlineRevision.create(
        fragment_id=fragment.id,
        frame_id=frame.id,
        polygon=polygon,
        run_id=run.id,
        provenance_id=envelope.id,
    )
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
        uncertainty=0.0,
        frame_id=pixels.id,
        transform_id=transform.id,
        provenance_id=None,
    )
    return FragmentOutline(
        fragment=fragment,
        frame=frame,
        outline=outline,
        observation=observation,
    )


def _join(
    left: FragmentOutline,
    right: FragmentOutline,
    run: AlgorithmRun,
    envelope: ProvenanceEnvelope,
    *,
    value: float,
    translation_x: float,
    translation_y: float = 0.0,
    rotation: float = 0.0,
) -> tuple[JoinHypothesis, RigidTransform]:
    pose = RigidTransform.create(
        from_frame=left.frame,
        to_frame=right.frame,
        rotation_radians=rotation,
        translation_x=translation_x,
        translation_y=translation_y,
        provenance_id=envelope.id,
    )
    join = JoinHypothesis.create(
        run_id=run.id,
        fragment_a_id=left.fragment.id,
        edge_a_id=uuid.uuid4(),
        fragment_b_id=right.fragment.id,
        edge_b_id=uuid.uuid4(),
        transform_id=pose.id,
        scores=(
            Score(
                value=value,
                run_id=run.id,
                channel="physical",
                hypothesis_type="join",
            ),
        ),
        provenance_id=envelope.id,
    )
    return join, pose


_PAGE_OWNER = uuid.UUID("12345678-1234-5678-1234-567812345678")


def _page() -> tuple[PageFrame, CoordinateFrame]:
    frame = CoordinateFrame.page_global_mm(owner_id=_PAGE_OWNER)
    page = PageFrame.create(
        frame,
        min_width_mm=0.0,
        max_width_mm=10000.0,
        min_height_mm=0.0,
        max_height_mm=10000.0,
    )
    return page, frame


def _mark(stream: StatusStream, join: JoinHypothesis, status: str = "proposed") -> None:
    stream.append(
        target_id=join.id,
        status="proposed",
        recorded_at=_RECORDED,
        actor="search-test",
    )
    if status != "proposed":
        stream.append(
            target_id=join.id,
            status=status,  # type: ignore[arg-type]
            recorded_at=_LATER,
            actor="search-test",
        )


def _build_chain(
    project: uuid.UUID,
    envelope: ProvenanceEnvelope,
    run: AlgorithmRun,
    count: int,
    *,
    score: float = -0.5,
    prefix: str = "f",
) -> tuple[
    list[FragmentOutline], list[JoinHypothesis], list[RigidTransform], StatusStream
]:
    """Build a chain of fragments joined edge to edge.

    Fragment i sits at x = i * 2.0 in page space. Join i connects
    fragment i to fragment i+1 with translation_x = -2.0, which places
    them adjacent without overlap.
    """
    outlines: list[FragmentOutline] = []
    joins: list[JoinHypothesis] = []
    poses: list[RigidTransform] = []
    events = StatusStream()
    for index in range(count):
        outlines.append(
            _outline(
                Fragment.catalogued(project_id=project, label=f"{prefix}{index}"),
                envelope,
            )
        )
    for index in range(count - 1):
        join, pose = _join(
            outlines[index],
            outlines[index + 1],
            run,
            envelope,
            value=score,
            translation_x=-2.0,
        )
        joins.append(join)
        poses.append(pose)
        _mark(events, join)
    return outlines, joins, poses, events


def _search(
    joins: tuple[JoinHypothesis, ...],
    poses: tuple[RigidTransform, ...],
    runs: tuple[AlgorithmRun, ...],
    events: StatusStream,
    outlines: tuple[FragmentOutline, ...],
    *,
    n: int = 2,
) -> AssemblySearch | FailedAssemblySearch:
    page, frame = _page()
    return AssemblySearchLog().search(
        joins,
        poses,
        runs,
        events,
        outlines,
        page,
        frame,
        n=n,
        translation_tolerance_mm=0.0,
        rotation_tolerance_radians=0.0,
        code_version="abc123",
        recorded_at=_RECORDED,
    )


# --- Reference implementation: version 2 exhaustive enumeration ---


def _reference_subsets(
    joins: tuple[JoinHypothesis, ...],
) -> tuple[tuple[JoinHypothesis, ...], ...]:
    """Test-local copy of the version 2 exhaustive subset enumerator."""
    ordered = tuple(sorted(joins, key=lambda join: join.id.bytes))
    groups: list[tuple[JoinHypothesis, ...]] = []
    for size in range(1, len(ordered) + 1):
        groups.extend(itertools.combinations(ordered, size))
    groups.sort(key=lambda group: tuple(join.id.bytes for join in group))
    return tuple(groups)


def _reference_search(
    joins: tuple[JoinHypothesis, ...],
    poses: tuple[RigidTransform, ...],
    runs: tuple[AlgorithmRun, ...],
    events: StatusStream,
    outlines: tuple[FragmentOutline, ...],
    *,
    n: int = 2,
) -> tuple[uuid.UUID, ...]:
    """Run the version 2 exhaustive search and return ordered assembly ids.

    Uses the same `_prepare` path as the real search so the envelope, run id,
    and assembly ids are identical. Only the subset enumeration differs:
    this reference enumerates all nonempty subsets exhaustively.
    """
    from prw.assembly_search import _admit, _prepare, _rank
    from prw.identity import content_id
    from prw.provenance import run_id_inputs

    page, frame = _page()
    prepared = _prepare(
        joins,
        poses,
        runs,
        events,
        outlines,
        page,
        frame,
        n=n,
        translation_tolerance_mm=0.0,
        rotation_tolerance_radians=0.0,
        code_version="abc123",
    )
    assert not isinstance(prepared, ProvenanceEnvelope), "prepare must succeed"
    admitted = tuple(join for join in prepared.joins if _admit(join, prepared) is None)
    admitted_fragments = tuple(
        sorted(
            (
                item.fragment.id
                for item in prepared.outlines.values()
                if item.fragment.identification_status in {"catalogued", "confirmed"}
            ),
            key=lambda fragment_id: fragment_id.bytes,
        )
    )
    completed_id = content_id(run_id_inputs(prepared.envelope, "completed", None))
    kept = []
    for subset in _reference_subsets(admitted):
        placed = _place_subset(subset, prepared)
        if placed is None:
            continue
        shifted = _shift(
            placed,
            {fid: prepared.outlines[fid].outline.polygon for fid in placed},
        )
        polygons = _polygons(shifted, prepared.outlines)
        if _overlaps(polygons):
            continue
        kept.append(
            _assembly(prepared, subset, shifted, admitted_fragments, completed_id)
        )
    ordered = _rank(kept, prepared.envelope, _RECORDED)
    return tuple(item.assembly.id for item in ordered[:n])


# --- Differential equivalence tests ---


def test_differential_chain_matches_exhaustive() -> None:
    """A 8-join chain: v3 must match the v2 exhaustive reference exactly."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines, joins, poses, events = _build_chain(project, envelope, run, 9)

    expected = _reference_search(
        tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3
    )
    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3)
    assert isinstance(result, AssemblySearch)
    actual = tuple(assembly.id for assembly in result.assemblies)
    assert actual == expected


def test_differential_multiple_components_match_exhaustive() -> None:
    """Two disconnected chains: v3 must match the v2 reference exactly."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines_a, joins_a, poses_a, events_a = _build_chain(
        project, envelope, run, 4, score=-0.5, prefix="a"
    )
    outlines_b, joins_b, poses_b, events_b = _build_chain(
        project, envelope, run, 4, score=-0.3, prefix="b"
    )
    outlines = outlines_a + outlines_b
    joins = joins_a + joins_b
    poses = poses_a + poses_b
    events = StatusStream()
    for event in events_a.events:
        events.append(
            target_id=event.target_id,
            status=event.status,
            recorded_at=event.recorded_at,
            actor=event.actor,
        )
    for event in events_b.events:
        events.append(
            target_id=event.target_id,
            status=event.status,
            recorded_at=event.recorded_at,
            actor=event.actor,
        )

    expected = _reference_search(
        tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3
    )
    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3)
    assert isinstance(result, AssemblySearch)
    actual = tuple(assembly.id for assembly in result.assemblies)
    assert actual == expected


def test_differential_equal_scores_match_exhaustive() -> None:
    """Equal scores exercise the strict pruning boundary at UB == threshold."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines, joins, poses, events = _build_chain(project, envelope, run, 6, score=1.0)

    expected = _reference_search(
        tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3
    )
    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3)
    assert isinstance(result, AssemblySearch)
    actual = tuple(assembly.id for assembly in result.assemblies)
    assert actual == expected


def test_differential_rejected_join_stays_contested() -> None:
    """A rejected join still produces a contested assembly, matching v2."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines: list[FragmentOutline] = []
    joins: list[JoinHypothesis] = []
    poses: list[RigidTransform] = []
    events = StatusStream()
    for index in range(4):
        outlines.append(
            _outline(
                Fragment.catalogued(project_id=project, label=f"r{index}"), envelope
            )
        )
    for index in range(3):
        join, pose = _join(
            outlines[index],
            outlines[index + 1],
            run,
            envelope,
            value=10.0 - index,
            translation_x=-2.0,
        )
        joins.append(join)
        poses.append(pose)
        _mark(events, join)
    _mark(events, joins[0], "rejected")

    expected = _reference_search(
        tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3
    )
    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3)
    assert isinstance(result, AssemblySearch)
    actual = tuple(assembly.id for assembly in result.assemblies)
    assert actual == expected
    assert len(result.contested) >= 1


def test_differential_unplaced_fragments_recorded() -> None:
    """Unplaced fragments from other components appear on every assembly."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines_a, joins_a, poses_a, events_a = _build_chain(project, envelope, run, 3)
    spare = _outline(Fragment.catalogued(project_id=project, label="spare"), envelope)
    outlines = [*outlines_a, spare]

    result = _search(
        tuple(joins_a), tuple(poses_a), (run,), events_a, tuple(outlines), n=1
    )
    assert isinstance(result, AssemblySearch)
    assert len(result.assemblies) >= 1
    for assembly in result.assemblies:
        assert spare.fragment.id in assembly.unplaced_fragment_ids


# --- Performance test that fails on version 2 ---


def test_performance_25_joins_completes_quickly() -> None:
    """25 admitted joins: v2 enumerates 2^25-1 = 33M subsets. v3 must finish.

    On version 2 this test would materialize 33,554,431 subsets and evaluate
    each one, taking minutes and gigabytes. Version 3 decomposes the chain
    into connected subsets and prunes by score bound.
    """
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines, joins, poses, events = _build_chain(project, envelope, run, 26)

    start = time.monotonic()
    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=5)
    elapsed = time.monotonic() - start

    assert isinstance(result, AssemblySearch)
    assert elapsed < 10.0, f"Search took {elapsed:.1f}s, expected < 10s"
    assert len(result.assemblies) >= 1


def test_performance_30_joins_multiple_components() -> None:
    """30 joins in 3 components of 10: v2 enumerates 2^30-1 subsets."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)

    all_outlines: list[FragmentOutline] = []
    all_joins: list[JoinHypothesis] = []
    all_poses: list[RigidTransform] = []
    events = StatusStream()

    for component in range(3):
        outlines, joins, poses, component_events = _build_chain(
            project,
            envelope,
            run,
            11,
            score=-0.1 * (component + 1),
            prefix=f"c{component}",
        )
        all_outlines.extend(outlines)
        all_joins.extend(joins)
        all_poses.extend(poses)
        for event in component_events.events:
            events.append(
                target_id=event.target_id,
                status=event.status,
                recorded_at=event.recorded_at,
                actor=event.actor,
            )

    start = time.monotonic()
    result = _search(
        tuple(all_joins),
        tuple(all_poses),
        (run,),
        events,
        tuple(all_outlines),
        n=5,
    )
    elapsed = time.monotonic() - start

    assert isinstance(result, AssemblySearch)
    assert elapsed < 10.0, f"Search took {elapsed:.1f}s, expected < 10s"
    assert len(result.assemblies) >= 1


# --- Budget failure path ---


def test_budget_exhaustion_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tiny node budget forces a failed run with no screening events."""
    import prw.assembly_search as module

    monkeypatch.setattr(module, "SEARCH_NODE_BUDGET", 3)

    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines, joins, poses, events = _build_chain(project, envelope, run, 10)

    log = AssemblySearchLog()
    page, frame = _page()
    result = log.search(
        tuple(joins),
        tuple(poses),
        (run,),
        events,
        tuple(outlines),
        page,
        frame,
        n=2,
        translation_tolerance_mm=0.0,
        rotation_tolerance_radians=0.0,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    assert isinstance(result, FailedAssemblySearch)
    assert result.run.status == "failed"
    assert result.run.attempt_id is not None
    assert result.run.assembly_ids == ()
    assert log.screening == ()
    assert log.assemblies == ()
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["search_strategy"] == "connected_component_branch_and_bound"
    assert blob["search_node_budget"] == 3


# --- Provenance ---


def test_parameter_blob_records_search_strategy() -> None:
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines, joins, poses, events = _build_chain(project, envelope, run, 4)

    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=2)
    assert isinstance(result, AssemblySearch)
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["search_strategy"] == "connected_component_branch_and_bound"
    assert blob["search_node_budget"] == SEARCH_NODE_BUDGET
    assert result.run.provenance.algorithm_version == "3"
    assert result.run.provenance.model_hash == "absent"
    content = result.run.provenance.content_mapping()
    assert "random_seed" not in content


def test_deterministic_repeated_run_returns_cached() -> None:
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines, joins, poses, events = _build_chain(project, envelope, run, 6)

    log = AssemblySearchLog()
    page, frame = _page()
    first = log.search(
        tuple(joins),
        tuple(poses),
        (run,),
        events,
        tuple(outlines),
        page,
        frame,
        n=2,
        translation_tolerance_mm=0.0,
        rotation_tolerance_radians=0.0,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    second = log.search(
        tuple(joins),
        tuple(poses),
        (run,),
        events,
        tuple(outlines),
        page,
        frame,
        n=2,
        translation_tolerance_mm=0.0,
        rotation_tolerance_radians=0.0,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    assert isinstance(first, AssemblySearch)
    assert first is second
