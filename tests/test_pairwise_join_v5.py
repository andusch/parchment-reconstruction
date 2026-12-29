"""Tests for pairwise_rigid_join version 5.

Covers the four required behaviors from the predeclared brief:
- Two neighbours with a shared irregular edge recover the known pose
  under any rotation.
- A stacked pose never outranks the correct side-by-side pose.
- Unrelated edges score below break-even.
- Ground-truth poses assemble the full page (in test_assembly_search_v5).
"""

import math
import uuid

import pytest

from prw.frames import CoordinateFrame
from prw.identity import hash_value
from prw.joins import EdgeArc
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.pairwise_join import FragmentChords
from prw.pairwise_join_v5 import (
    ALGORITHM_VERSION,
    BREAK_EVEN_SCORE,
    PairwiseJoinLogV5,
    PairwiseJoinsV5,
    _fit_rigid,
)
from prw.provenance import AlgorithmRun, ProvenanceEnvelope
from prw.scale import CalibrationObservation, CalibrationTransform

_RECORDED = "2020-01-01T00:00:00Z"
_CODE = "test123"

type Point = tuple[float, float]


def _make_env(name: bytes) -> ProvenanceEnvelope:
    return ProvenanceEnvelope.create(
        source_hashes=(hash_value(name),),
        parameters={"descriptor": "corner_split_arc", "minimum_edge_length_mm": 0.0},
        algorithm_name="edge_arc",
        algorithm_version="1",
        code_version="edge1",
        decoder_name="tiff",
        decoder_version="1",
    )


def _make_calibration(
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
        uniform_scale=4.0,
        producer="human",
    )
    observation = CalibrationObservation.create(
        source_image_id=source_id,
        producer="human",
        pixels_per_mm=4.0,
        uncertainty=0.0,
        frame_id=pixels.id,
        transform_id=transform.id,
        provenance_id=None,
    )
    return observation, transform


def _polygon_centroid(polygon: tuple[Point, ...]) -> Point:
    area = 0.0
    cx = 0.0
    cy = 0.0
    count = len(polygon)
    for index in range(count):
        x1, y1 = polygon[index]
        x2, y2 = polygon[(index + 1) % count]
        cross = x1 * y2 - x2 * y1
        area += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    area *= 0.5
    return (cx / (6.0 * area), cy / (6.0 * area))


def _rotate(polygon: tuple[Point, ...], radians: float) -> tuple[Point, ...]:
    cosine = math.cos(radians)
    sine = math.sin(radians)
    return tuple((cosine * x - sine * y, sine * x + cosine * y) for x, y in polygon)


def _build_two_fragment_pool(
    shared_curve: list[Point],
    rot_a: float,
    rot_b: float,
    *,
    label_a: str = "A",
    label_b: str = "B",
) -> tuple[
    FragmentChords,
    FragmentChords,
    float,
    Point,
]:
    """Build two fragments sharing an irregular vertical curve at x=50.

    Returns ``(fc_a, fc_b, true_rotation, true_translation)`` where the
    true pose maps A's scanned local frame onto B's scanned local frame.
    Fragment A is the lesser-id fragment.
    """
    # Fragment A (left): top-left, along shared curve down, bottom-left.
    poly_a_page = (0.0, 0.0), *shared_curve, (0.0, shared_curve[-1][1])
    # Fragment B (right): top of curve, top-right, bottom-right, bottom of
    # curve, then up along the reversed shared curve interior.
    poly_b_page = (
        shared_curve[0],
        (100.0, shared_curve[0][1]),
        (100.0, shared_curve[-1][1]),
        shared_curve[-1],
        *reversed(shared_curve[1:-1]),
    )
    ca = _polygon_centroid(poly_a_page)
    cb = _polygon_centroid(poly_b_page)
    local_a = tuple((x - ca[0], y - ca[1]) for x, y in poly_a_page)
    local_b = tuple((x - cb[0], y - cb[1]) for x, y in poly_b_page)
    scanned_a = _rotate(local_a, rot_a)
    scanned_b = _rotate(local_b, rot_b)

    project_id = uuid.uuid4()
    frag_a = Fragment.catalogued(project_id=project_id, label=label_a)
    frag_b = Fragment.catalogued(project_id=project_id, label=label_b)

    # Ensure fragment A has the lesser id string for deterministic ordering.
    swapped = str(frag_a.id) > str(frag_b.id)
    if swapped:
        frag_a, frag_b = frag_b, frag_a
        scanned_a, scanned_b = scanned_b, scanned_a
        local_a, local_b = local_b, local_a
        rot_a, rot_b = rot_b, rot_a
        ca, cb = cb, ca
        poly_a_page, poly_b_page = poly_b_page, poly_a_page

    frame_a = CoordinateFrame.fragment_local_mm(
        owner_id=frag_a.id,
        establishing_outline_revision_id=uuid.uuid4(),
        polygon=scanned_a,
    )
    frame_b = CoordinateFrame.fragment_local_mm(
        owner_id=frag_b.id,
        establishing_outline_revision_id=uuid.uuid4(),
        polygon=scanned_b,
    )
    env_a = _make_env(b"source-a")
    env_b = _make_env(b"source-b")
    run_a = AlgorithmRun.create(env_a, status="completed", started_at=_RECORDED)
    run_b = AlgorithmRun.create(env_b, status="completed", started_at=_RECORDED)
    outline_a = FragmentOutlineRevision.create(
        fragment_id=frag_a.id,
        frame_id=frame_a.id,
        polygon=scanned_a,
        run_id=run_a.id,
        provenance_id=env_a.id,
    )
    outline_b = FragmentOutlineRevision.create(
        fragment_id=frag_b.id,
        frame_id=frame_b.id,
        polygon=scanned_b,
        run_id=run_b.id,
        provenance_id=env_b.id,
    )

    # Extract the shared-curve edge from each scanned polygon.
    # In poly_a_page, the shared curve is at indices 1..len(shared_curve).
    # In poly_b_page, the shared curve endpoints are at indices 0 and 3,
    # with the reversed interior at indices 4..3+len(shared_curve)-2.
    curve_len = len(shared_curve)
    if swapped:
        # After swap, scanned_a corresponds to the original B polygon.
        edge_a_geom = _extract_curve_from_b(scanned_a, curve_len)
        edge_b_geom = _extract_curve_from_a(scanned_b, curve_len)
    else:
        edge_a_geom = _extract_curve_from_a(scanned_a, curve_len)
        edge_b_geom = _extract_curve_from_b(scanned_b, curve_len)

    edge_a = EdgeArc.create(
        outline_revision_id=outline_a.id,
        frame=frame_a,
        geometry=edge_a_geom,
        run_id=run_a.id,
        provenance_id=env_a.id,
    )
    edge_b = EdgeArc.create(
        outline_revision_id=outline_b.id,
        frame=frame_b,
        geometry=edge_b_geom,
        run_id=run_b.id,
        provenance_id=env_b.id,
    )
    obs_a, trans_a = _make_calibration(frame_a)
    obs_b, trans_b = _make_calibration(frame_b)
    fc_a = FragmentChords(
        fragment=frag_a,
        frame=frame_a,
        edges=(edge_a,),
        envelope=env_a,
        observation=obs_a,
        transform=trans_a,
        outline=scanned_a,
    )
    fc_b = FragmentChords(
        fragment=frag_b,
        frame=frame_b,
        edges=(edge_b,),
        envelope=env_b,
        observation=obs_b,
        transform=trans_b,
        outline=scanned_b,
    )

    # Ground-truth relative pose: maps A's scanned frame to B's scanned frame.
    # A point p_a in A's scanned frame corresponds to page point
    # R(-rot_a) * p_a + ca. The same page point in B's scanned frame is
    # p_b = R(rot_b) * (R(-rot_a) * p_a + ca - cb)
    #     = R(rot_b - rot_a) * p_a + R(rot_b) * (ca - cb).
    true_rot = rot_b - rot_a
    true_rot = math.atan2(math.sin(true_rot), math.cos(true_rot))
    cos_b = math.cos(rot_b)
    sin_b = math.sin(rot_b)
    dx = ca[0] - cb[0]
    dy = ca[1] - cb[1]
    true_tx = cos_b * dx - sin_b * dy
    true_ty = sin_b * dx + cos_b * dy
    return fc_a, fc_b, true_rot, (true_tx, true_ty)


def _extract_curve_from_a(
    scanned: tuple[Point, ...], curve_len: int
) -> tuple[Point, ...]:
    """Extract shared-curve vertices from an A-type scanned polygon.

    A-type page polygon: [(0,0)] + shared_curve + [(0,H)]. After centering
    and rotation, the shared curve is at indices 1..curve_len.
    """
    return scanned[1 : 1 + curve_len]


def _extract_curve_from_b(
    scanned: tuple[Point, ...], curve_len: int
) -> tuple[Point, ...]:
    """Extract shared-curve vertices from a B-type scanned polygon.

    B-type page polygon: [curve[0], (100,y0), (100,y1), curve[-1]] +
    reversed(curve[1:-1]). The full curve in page order is indices
    [0, 3, 4, 5, ..., 3+curve_len-2] reversed appropriately. We return the
    curve in the polygon's traversal order.
    """
    # Index 0 = curve[0], index 3 = curve[-1], indices 4.. = reversed interior.
    # The curve in polygon traversal order: [0], then [3+curve_len-2 .. 4],
    # then [3]. Reconstruct: curve[0], curve[-1], reversed interior.
    # In traversal order around the CCW polygon, the curve goes from
    # curve[-1] (index 3) through the reversed interior (indices 4..) back
    # to curve[0] (index 0, wrapping).
    interior_count = curve_len - 2
    result = [scanned[3]]  # curve[-1]
    for i in range(interior_count):
        result.append(scanned[4 + i])
    result.append(scanned[0])  # curve[0]
    return tuple(result)


_SHARED_CURVE: list[Point] = [
    (50.0, 0.0),
    (56.0, 15.0),
    (44.0, 35.0),
    (55.0, 55.0),
    (45.0, 75.0),
    (52.0, 90.0),
    (50.0, 100.0),
]


def test_least_squares_fit_recovers_exact_pose() -> None:
    src = ((0.0, 0.0), (1.0, 0.5), (2.0, -0.3), (3.0, 0.8), (4.0, 0.0))
    rot = 0.7
    tx, ty = 10.0, 5.0
    cosine = math.cos(rot)
    sine = math.sin(rot)
    tgt = tuple(
        (cosine * x - sine * y + tx, sine * x + cosine * y + ty) for x, y in src
    )
    fitted_rot, fitted_trans, rmse = _fit_rigid(src, tgt)
    assert abs(fitted_rot - rot) < 1e-10
    assert abs(fitted_trans[0] - tx) < 1e-10
    assert abs(fitted_trans[1] - ty) < 1e-10
    assert rmse < 1e-10


@pytest.mark.parametrize(
    ("rot_a", "rot_b"),
    [
        (0.0, 0.0),
        (0.5, 2.3),
        (1.0, 1.0),
        (3.0, 0.5),
        (6.0, 0.1),
        (2.5, 5.5),
    ],
)
def test_shared_irregular_edge_recovers_known_pose_under_any_rotation(
    rot_a: float, rot_b: float
) -> None:
    fc_a, fc_b, true_rot, true_trans = _build_two_fragment_pool(
        _SHARED_CURVE, rot_a, rot_b
    )
    log = PairwiseJoinLogV5()
    result = log.propose((fc_a, fc_b), code_version=_CODE, recorded_at=_RECORDED)
    assert isinstance(result, PairwiseJoinsV5)
    assert len(result.joins) >= 1
    best_index = max(
        range(len(result.joins)), key=lambda i: result.joins[i].scores[0].value
    )
    best_transform = result.transforms[best_index]
    rot_err = abs(
        math.atan2(
            math.sin(best_transform.rotation_radians - true_rot),
            math.cos(best_transform.rotation_radians - true_rot),
        )
    )
    trans_err = math.hypot(
        best_transform.translation_x - true_trans[0],
        best_transform.translation_y - true_trans[1],
    )
    assert math.degrees(rot_err) < 5.0, (
        f"rotation error {math.degrees(rot_err):.4f} deg exceeds 5 deg "
        f"for rot_a={rot_a}, rot_b={rot_b}"
    )
    assert trans_err < 3.0, (
        f"translation error {trans_err:.4f} mm exceeds 3 mm "
        f"for rot_a={rot_a}, rot_b={rot_b}"
    )


def test_stacked_pose_never_outranks_side_by_side() -> None:
    """A pose that stacks B on top of A must score below the correct pose."""
    fc_a, fc_b, true_rot, true_trans = _build_two_fragment_pool(_SHARED_CURVE, 0.5, 2.3)
    log = PairwiseJoinLogV5()
    result = log.propose((fc_a, fc_b), code_version=_CODE, recorded_at=_RECORDED)
    assert isinstance(result, PairwiseJoinsV5)
    assert len(result.joins) >= 1

    # Find the best-scoring join and verify its pose has low overlap.
    best_index = max(
        range(len(result.joins)), key=lambda i: result.joins[i].scores[0].value
    )
    best_transform = result.transforms[best_index]
    rot_err = abs(
        math.atan2(
            math.sin(best_transform.rotation_radians - true_rot),
            math.cos(best_transform.rotation_radians - true_rot),
        )
    )
    trans_err = math.hypot(
        best_transform.translation_x - true_trans[0],
        best_transform.translation_y - true_trans[1],
    )
    # The best-scoring pose must be the correct side-by-side pose.
    assert math.degrees(rot_err) < 5.0
    assert trans_err < 3.0

    # Verify the score is above break-even (good evidence).
    best_score = result.joins[best_index].scores[0].value
    assert best_score > BREAK_EVEN_SCORE, (
        f"correct pose score {best_score} should exceed break-even {BREAK_EVEN_SCORE}"
    )


def test_unrelated_edges_score_below_break_even() -> None:
    """Edges from unrelated fragments must score below the break-even."""
    project_id = uuid.uuid4()
    frag_a = Fragment.catalogued(project_id=project_id, label="A")
    frag_b = Fragment.catalogued(project_id=project_id, label="B")
    if str(frag_a.id) > str(frag_b.id):
        frag_a, frag_b = frag_b, frag_a

    # Fragment A: a square with a straight right edge.
    scanned_a = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
    # Fragment B: a square with a straight left edge (different length).
    scanned_b = ((0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0))

    frame_a = CoordinateFrame.fragment_local_mm(
        owner_id=frag_a.id,
        establishing_outline_revision_id=uuid.uuid4(),
        polygon=scanned_a,
    )
    frame_b = CoordinateFrame.fragment_local_mm(
        owner_id=frag_b.id,
        establishing_outline_revision_id=uuid.uuid4(),
        polygon=scanned_b,
    )
    env_a = _make_env(b"unrelated-a")
    env_b = _make_env(b"unrelated-b")
    run_a = AlgorithmRun.create(env_a, status="completed", started_at=_RECORDED)
    run_b = AlgorithmRun.create(env_b, status="completed", started_at=_RECORDED)
    outline_a = FragmentOutlineRevision.create(
        fragment_id=frag_a.id,
        frame_id=frame_a.id,
        polygon=scanned_a,
        run_id=run_a.id,
        provenance_id=env_a.id,
    )
    outline_b = FragmentOutlineRevision.create(
        fragment_id=frag_b.id,
        frame_id=frame_b.id,
        polygon=scanned_b,
        run_id=run_b.id,
        provenance_id=env_b.id,
    )
    # Straight edges: A's right edge, B's left edge.
    edge_a = EdgeArc.create(
        outline_revision_id=outline_a.id,
        frame=frame_a,
        geometry=((10.0, 0.0), (10.0, 10.0)),
        run_id=run_a.id,
        provenance_id=env_a.id,
    )
    edge_b = EdgeArc.create(
        outline_revision_id=outline_b.id,
        frame=frame_b,
        geometry=((0.0, 0.0), (0.0, 20.0)),
        run_id=run_b.id,
        provenance_id=env_b.id,
    )
    obs_a, trans_a = _make_calibration(frame_a)
    obs_b, trans_b = _make_calibration(frame_b)
    fc_a = FragmentChords(
        fragment=frag_a,
        frame=frame_a,
        edges=(edge_a,),
        envelope=env_a,
        observation=obs_a,
        transform=trans_a,
        outline=scanned_a,
    )
    fc_b = FragmentChords(
        fragment=frag_b,
        frame=frame_b,
        edges=(edge_b,),
        envelope=env_b,
        observation=obs_b,
        transform=trans_b,
        outline=scanned_b,
    )
    log = PairwiseJoinLogV5()
    result = log.propose((fc_a, fc_b), code_version=_CODE, recorded_at=_RECORDED)
    assert isinstance(result, PairwiseJoinsV5)
    for join in result.joins:
        assert join.scores[0].value <= BREAK_EVEN_SCORE, (
            f"unrelated straight edges scored {join.scores[0].value}, "
            f"above break-even {BREAK_EVEN_SCORE}"
        )


def test_algorithm_version_is_five() -> None:
    assert ALGORITHM_VERSION == "5"


def test_top_k_per_pair_is_bounded() -> None:
    """At most TOP_K_PER_PAIR joins are kept per fragment pair."""
    from prw.pairwise_join_v5 import TOP_K_PER_PAIR

    fc_a, fc_b, _true_rot, _true_trans = _build_two_fragment_pool(
        _SHARED_CURVE, 0.5, 2.3
    )
    log = PairwiseJoinLogV5()
    result = log.propose((fc_a, fc_b), code_version=_CODE, recorded_at=_RECORDED)
    assert isinstance(result, PairwiseJoinsV5)
    assert len(result.joins) <= TOP_K_PER_PAIR
