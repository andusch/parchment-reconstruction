"""Version 4 search: signed join contributions, weak-join rejection, equivalence.

These tests prove the version 4 score
``signed_join_contribution_sum_minus_range_penalty`` lets a consistent
multi-fragment assembly outrank its single pairs, keeps weak joins out, and
preserves the branch-and-bound equivalence with exhaustive enumeration on
small inputs. All fixtures are synthetic.
"""

import itertools
import json
import math
import uuid

from prw.assembly_search import (
    BREAK_EVEN_SCORE,
    SEARCH_NODE_BUDGET,
    AssemblySearch,
    AssemblySearchLog,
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
        algorithm_version="4",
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


def _search(
    joins: tuple[JoinHypothesis, ...],
    poses: tuple[RigidTransform, ...],
    runs: tuple[AlgorithmRun, ...],
    events: StatusStream,
    outlines: tuple[FragmentOutline, ...],
    *,
    n: int = 2,
) -> AssemblySearch:
    page, frame = _page()
    result = AssemblySearchLog().search(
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
    assert isinstance(result, AssemblySearch)
    return result


def _build_chain(
    project: uuid.UUID,
    envelope: ProvenanceEnvelope,
    run: AlgorithmRun,
    count: int,
    *,
    score: float,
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


# --- Test: a consistent 3+ fragment assembly outranks its single pairs ---


def test_consistent_three_fragment_assembly_outranks_single_pairs() -> None:
    """Three fragments with two good joins outrank either single pair.

    In v3, all join scores are <= 0, so sum(two joins) < sum(one join).
    In v4, each good join contributes s + ln(2) > 0, so the three-fragment
    assembly scores higher than any single pair.
    """
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    # Good join score: above break-even (-ln(2) ~ -0.693), so contribution > 0.
    good_score = -0.2
    outlines, joins, poses, events = _build_chain(
        project, envelope, run, 3, score=good_score
    )

    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3)

    assert len(result.assemblies) >= 1
    top = result.assemblies[0]
    # The top assembly places all 3 fragments (2 joins).
    assert len(top.placements) == 3
    assert len(top.join_ids) == 2
    # Its score exceeds any single-pair assembly score.
    contribution = good_score - BREAK_EVEN_SCORE
    assert contribution > 0.0
    expected_top = 2 * contribution
    assert top.scores[0].value == expected_top
    # Single-pair assemblies score one contribution each.
    for assembly in result.assemblies[1:]:
        if len(assembly.join_ids) == 1:
            assert assembly.scores[0].value == contribution
            assert top.scores[0].value > assembly.scores[0].value


def test_four_fragment_assembly_outranks_all_pairs() -> None:
    """Four fragments with three good joins outrank every single pair."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    good_score = -0.1
    outlines, joins, poses, events = _build_chain(
        project, envelope, run, 4, score=good_score
    )

    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=5)

    top = result.assemblies[0]
    assert len(top.placements) == 4
    assert len(top.join_ids) == 3
    contribution = good_score - BREAK_EVEN_SCORE
    assert top.scores[0].value == 3 * contribution


# --- Test: a weak join is not added ---


def test_weak_join_is_not_added_to_a_good_pair() -> None:
    """A join scoring below break-even subtracts, so it is not added.

    A good pair (one strong join) plus a weak join (below break-even) scores
    lower than the good pair alone. The weak join stays unplaced.
    """
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines: list[FragmentOutline] = []
    joins: list[JoinHypothesis] = []
    poses: list[RigidTransform] = []
    events = StatusStream()
    for index in range(3):
        outlines.append(
            _outline(
                Fragment.catalogued(project_id=project, label=f"w{index}"), envelope
            )
        )
    # Strong join between fragment 0 and 1.
    strong, strong_pose = _join(
        outlines[0], outlines[1], run, envelope, value=-0.1, translation_x=-2.0
    )
    # Weak join between fragment 1 and 2: score well below break-even.
    weak, weak_pose = _join(
        outlines[1], outlines[2], run, envelope, value=-5.0, translation_x=-2.0
    )
    joins.extend((strong, weak))
    poses.extend((strong_pose, weak_pose))
    _mark(events, strong)
    _mark(events, weak)

    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3)

    top = result.assemblies[0]
    # The top assembly is the strong pair alone; the weak join is not added.
    assert len(top.join_ids) == 1
    assert top.join_ids == (strong.id,)
    assert len(top.placements) == 2
    strong_contribution = -0.1 - BREAK_EVEN_SCORE
    weak_contribution = -5.0 - BREAK_EVEN_SCORE
    assert weak_contribution < 0.0
    assert top.scores[0].value == strong_contribution
    # The three-fragment assembly (both joins) scores lower.
    both_score = strong_contribution + weak_contribution
    assert both_score < strong_contribution


def test_fragment_with_only_weak_joins_stays_unplaced() -> None:
    """A fragment connected only by weak joins is recorded as unplaced."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines: list[FragmentOutline] = []
    joins: list[JoinHypothesis] = []
    poses: list[RigidTransform] = []
    events = StatusStream()
    for index in range(3):
        outlines.append(
            _outline(
                Fragment.catalogued(project_id=project, label=f"u{index}"), envelope
            )
        )
    strong, strong_pose = _join(
        outlines[0], outlines[1], run, envelope, value=-0.1, translation_x=-2.0
    )
    weak, weak_pose = _join(
        outlines[1], outlines[2], run, envelope, value=-5.0, translation_x=-2.0
    )
    joins.extend((strong, weak))
    poses.extend((strong_pose, weak_pose))
    _mark(events, strong)
    _mark(events, weak)

    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=1)

    top = result.assemblies[0]
    placed_ids = {p.fragment_id for p in top.placements}
    assert outlines[2].fragment.id not in placed_ids
    assert outlines[2].fragment.id in top.unplaced_fragment_ids


# --- Test: pruned search matches exhaustive search on small inputs ---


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
    """Run the exhaustive search and return ordered assembly ids."""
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


def test_pruned_search_matches_exhaustive_with_mixed_sign_contributions() -> None:
    """Mixed positive and negative contributions: pruned == exhaustive."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines: list[FragmentOutline] = []
    joins: list[JoinHypothesis] = []
    poses: list[RigidTransform] = []
    events = StatusStream()
    for index in range(5):
        outlines.append(
            _outline(
                Fragment.catalogued(project_id=project, label=f"m{index}"), envelope
            )
        )
    # Chain with mixed scores: some above break-even, some below.
    scores = [-0.1, -3.0, -0.2, -4.0]
    for index, score in enumerate(scores):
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

    expected = _reference_search(
        tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=4
    )
    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=4)
    actual = tuple(assembly.id for assembly in result.assemblies)
    assert actual == expected


def test_pruned_search_matches_exhaustive_all_positive_contributions() -> None:
    """All joins above break-even: the bound cannot prune, still exact."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines, joins, poses, events = _build_chain(project, envelope, run, 6, score=0.5)

    expected = _reference_search(
        tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3
    )
    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3)
    actual = tuple(assembly.id for assembly in result.assemblies)
    assert actual == expected


def test_pruned_search_matches_exhaustive_all_negative_contributions() -> None:
    """All joins below break-even: same regime as v3, still exact."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines, joins, poses, events = _build_chain(project, envelope, run, 6, score=-3.0)

    expected = _reference_search(
        tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3
    )
    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3)
    actual = tuple(assembly.id for assembly in result.assemblies)
    assert actual == expected


# --- Test: parameter blob records v4 constants ---


def test_parameter_blob_records_v4_score_constants() -> None:
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines, joins, poses, events = _build_chain(project, envelope, run, 3, score=-0.2)

    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=2)
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["score"] == "signed_join_contribution_sum_minus_range_penalty"
    assert blob["break_even_score"] == BREAK_EVEN_SCORE
    assert blob["break_even_score"] == -math.log(2.0)
    assert (
        blob["break_even_derivation"]
        == "negative_log1p_of_calibrated_candidate_threshold_over_itself"
    )
    assert blob["break_even_label"] == "mangalia_synthetic_development_v1"
    assert blob["contribution_transform"] == "join_score_minus_break_even"
    assert result.run.provenance.algorithm_version == "4"
    assert blob["search_strategy"] == "connected_component_branch_and_bound"
    assert blob["search_node_budget"] == SEARCH_NODE_BUDGET


# --- Test: break-even boundary behavior ---


def test_join_at_break_even_contributes_zero() -> None:
    """A join scoring exactly at break-even adds nothing to the assembly."""
    project = uuid.uuid4()
    envelope = _envelope()
    run = _run(envelope)
    outlines: list[FragmentOutline] = []
    joins: list[JoinHypothesis] = []
    poses: list[RigidTransform] = []
    events = StatusStream()
    for index in range(3):
        outlines.append(
            _outline(
                Fragment.catalogued(project_id=project, label=f"b{index}"), envelope
            )
        )
    strong, strong_pose = _join(
        outlines[0], outlines[1], run, envelope, value=-0.1, translation_x=-2.0
    )
    # Join scoring exactly at break-even: contribution is zero.
    edge, edge_pose = _join(
        outlines[1],
        outlines[2],
        run,
        envelope,
        value=BREAK_EVEN_SCORE,
        translation_x=-2.0,
    )
    joins.extend((strong, edge))
    poses.extend((strong_pose, edge_pose))
    _mark(events, strong)
    _mark(events, edge)

    result = _search(tuple(joins), tuple(poses), (run,), events, tuple(outlines), n=3)

    strong_contribution = -0.1 - BREAK_EVEN_SCORE
    # The pair alone and the triple score the same (edge contributes zero).
    # Both are kept; the tie breaks by content-derived id ascending.
    scores = sorted(
        (assembly.scores[0].value for assembly in result.assemblies), reverse=True
    )
    assert scores[0] == strong_contribution
    assert scores[1] == strong_contribution
