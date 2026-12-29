"""Version 5 assembly search: area-based overlap tolerance.

Proves that ground-truth join poses assemble the full page under the
version 5 overlap check (bounding-box-intersection grid sampling with a
documented 0.01 mm^2 tolerance), while stacked fragments are still
rejected. All fixtures are synthetic.
"""

import uuid

from prw.assembly_search_v5 import (
    ALGORITHM_VERSION,
    OVERLAP_TOLERANCE_MM2,
    AssemblySearch,
    AssemblySearchLog,
    FragmentOutline,
    _overlap_area_exceeds_tolerance,
    _overlaps,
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

type Point = tuple[float, float]


def _envelope() -> ProvenanceEnvelope:
    return ProvenanceEnvelope.create(
        source_hashes=(hash_value(b"synthetic-source"),),
        parameters={"clearance": 0.2},
        algorithm_name="pairwise_rigid_join",
        algorithm_version="5",
        code_version="join123",
        decoder_name="tiff",
        decoder_version="1",
    )


def _run(envelope: ProvenanceEnvelope) -> AlgorithmRun:
    return AlgorithmRun.create(envelope, status="completed", started_at=_RECORDED)


def _outline(
    fragment: Fragment,
    envelope: ProvenanceEnvelope,
    polygon: tuple[Point, ...],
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


def _mark(stream: StatusStream, join: JoinHypothesis) -> None:
    stream.append(
        target_id=join.id,
        status="proposed",
        recorded_at=_RECORDED,
        actor="search-test",
    )


# ---------------------------------------------------------------------------
# Overlap check unit tests
# ---------------------------------------------------------------------------


def test_adjacent_rectangles_have_zero_overlap() -> None:
    """Two rectangles sharing an edge have zero overlap area."""
    left = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
    right = ((10.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0))
    assert not _overlap_area_exceeds_tolerance(left, right)


def test_stacked_rectangles_exceed_tolerance() -> None:
    """Two identical rectangles stacked on top of each other overlap."""
    rect = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
    assert _overlap_area_exceeds_tolerance(rect, rect)


def test_partially_overlapping_rectangles_exceed_tolerance() -> None:
    """Rectangles overlapping by 5x10 mm exceed the 0.01 mm^2 tolerance."""
    left = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
    right = ((5.0, 0.0), (15.0, 0.0), (15.0, 10.0), (5.0, 10.0))
    assert _overlap_area_exceeds_tolerance(left, right)


def test_disjoint_rectangles_have_zero_overlap() -> None:
    left = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
    right = ((20.0, 0.0), (30.0, 0.0), (30.0, 10.0), (20.0, 10.0))
    assert not _overlap_area_exceeds_tolerance(left, right)


def test_irregular_adjacent_polygons_have_zero_overlap() -> None:
    """Two polygons sharing a jagged boundary have zero overlap."""
    shared = [(10.0, 0.0), (12.0, 3.0), (8.0, 6.0), (11.0, 10.0)]
    # Left fragment (CCW, +y down): top-left, along curve down, bottom-left.
    left = ((0.0, 0.0), *shared, (0.0, 10.0))
    # Right fragment (CCW): top of curve, top-right, bottom-right, bottom of
    # curve, then up along the reversed curve interior.
    right = (
        shared[0],
        (20.0, 0.0),
        (20.0, 10.0),
        shared[-1],
        *reversed(shared[1:-1]),
    )
    assert not _overlap_area_exceeds_tolerance(left, right)


def test_overlaps_mapping_detects_stacked_pair() -> None:
    rect_a = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
    rect_b = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
    id_a = uuid.uuid4()
    id_b = uuid.uuid4()
    assert _overlaps({id_a: rect_a, id_b: rect_b})


def test_overlaps_mapping_accepts_adjacent_pair() -> None:
    rect_a = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
    rect_b = ((10.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0))
    id_a = uuid.uuid4()
    id_b = uuid.uuid4()
    assert not _overlaps({id_a: rect_a, id_b: rect_b})


# ---------------------------------------------------------------------------
# Full assembly search with ground-truth poses
# ---------------------------------------------------------------------------


def test_ground_truth_poses_assemble_full_page() -> None:
    """Three fragments with ground-truth join poses assemble the full page.

    Fragment A: rectangle (0,0)-(10,10) in its local frame.
    Fragment B: rectangle (0,0)-(10,10) in its local frame, placed to the
    right of A (join translation +10 in x).
    Fragment C: rectangle (0,0)-(10,10) in its local frame, placed below A
    (join translation +10 in y from A).

    The ground-truth assembly places all three fragments without overlap.
    """
    envelope = _envelope()
    run = _run(envelope)
    project_id = uuid.uuid4()
    frag_a = Fragment.catalogued(project_id=project_id, label="A")
    frag_b = Fragment.catalogued(project_id=project_id, label="B")
    frag_c = Fragment.catalogued(project_id=project_id, label="C")
    # Order fragments by id for deterministic join direction.
    fragments = sorted((frag_a, frag_b, frag_c), key=lambda f: str(f.id))
    frag_a, frag_b, frag_c = fragments

    rect: tuple[Point, ...] = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
    outline_a = _outline(frag_a, envelope, rect)
    outline_b = _outline(frag_b, envelope, rect)
    outline_c = _outline(frag_c, envelope, rect)

    # Ground-truth joins: A-B side by side (B is +10 in x from A),
    # A-C stacked vertically (C is +10 in y from A).
    # The join pose maps A's frame to B's frame. For B to be placed at
    # +10x relative to A, the pose translation is (-10, 0) because the
    # assembly search composes page_B = page_A ∘ inverse(join).
    # Wait: page_B ∘ join = page_A, so page_B = page_A ∘ inverse(join).
    # If join maps A's frame to B's frame with translation (tx, ty), then
    # a point p in A's frame maps to p + (tx, ty) in B's frame.
    # For B to appear at +10x in the page when A is at origin:
    # page_A(p) = p (A at origin), page_B(q) = q + (10, 0) (B at +10x).
    # page_A = page_B ∘ join means p = join(p) + (10, 0), so join(p) = p - (10, 0).
    # So the join translation is (-10, 0).
    join_ab, pose_ab = _join(
        outline_a,
        outline_b,
        run,
        envelope,
        value=-0.1,
        translation_x=-10.0,
        translation_y=0.0,
    )
    join_ac, pose_ac = _join(
        outline_a,
        outline_c,
        run,
        envelope,
        value=-0.1,
        translation_x=0.0,
        translation_y=-10.0,
    )

    stream = StatusStream()
    _mark(stream, join_ab)
    _mark(stream, join_ac)

    page, frame = _page()
    result = AssemblySearchLog().search(
        (join_ab, join_ac),
        (pose_ab, pose_ac),
        (run,),
        stream,
        (outline_a, outline_b, outline_c),
        page,
        frame,
        n=3,
        translation_tolerance_mm=0.001,
        rotation_tolerance_radians=0.001,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    assert isinstance(result, AssemblySearch), (
        f"Expected AssemblySearch, got {type(result).__name__}"
    )
    assert len(result.assemblies) >= 1, "No assembly found"

    # The best assembly should place all three fragments.
    best = result.assemblies[0]
    placed_ids = {p.fragment_id for p in best.placements}
    assert placed_ids == {frag_a.id, frag_b.id, frag_c.id}, (
        f"Expected all 3 fragments placed, got {len(placed_ids)}: {placed_ids}"
    )
    assert len(best.unplaced_fragment_ids) == 0


def test_stacked_poses_are_rejected_by_overlap_check() -> None:
    """A join pose that stacks B on top of A is rejected by overlap check."""
    envelope = _envelope()
    run = _run(envelope)
    project_id = uuid.uuid4()
    frag_a = Fragment.catalogued(project_id=project_id, label="A")
    frag_b = Fragment.catalogued(project_id=project_id, label="B")
    fragments = sorted((frag_a, frag_b), key=lambda f: str(f.id))
    frag_a, frag_b = fragments

    rect: tuple[Point, ...] = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
    outline_a = _outline(frag_a, envelope, rect)
    outline_b = _outline(frag_b, envelope, rect)

    # Stacked pose: translation (0, 0) means B is at the same position as A.
    join_ab, pose_ab = _join(
        outline_a,
        outline_b,
        run,
        envelope,
        value=-0.1,
        translation_x=0.0,
        translation_y=0.0,
    )

    stream = StatusStream()
    _mark(stream, join_ab)

    page, frame = _page()
    result = AssemblySearchLog().search(
        (join_ab,),
        (pose_ab,),
        (run,),
        stream,
        (outline_a, outline_b),
        page,
        frame,
        n=3,
        translation_tolerance_mm=0.001,
        rotation_tolerance_radians=0.001,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    assert isinstance(result, AssemblySearch)
    # The stacked pose should be rejected by the overlap check, so no
    # assembly placing both fragments should exist.
    for assembly in result.assemblies:
        placed_ids = {p.fragment_id for p in assembly.placements}
        assert placed_ids != {frag_a.id, frag_b.id}, (
            "Stacked pose should not produce a two-fragment assembly"
        )


def test_version_is_five() -> None:
    assert ALGORITHM_VERSION == "5"


def test_overlap_tolerance_is_documented() -> None:
    assert OVERLAP_TOLERANCE_MM2 == 0.01
