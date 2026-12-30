"""Assemble in pixel space from the joins and outlines a project stores.

``prw assemble --project --pixel-space`` reads stored evidence without
requiring a measured ``pixels_per_mm`` calibration. It never invents a
millimetre scale: the shared page frame is a ``source_pixels`` coordinate
frame (unit ``px``) owned by a project-scoped id, the parameter blob records
``length_unit`` ``px`` and ``calibration`` ``absent``, and overlap limits
are enforced in square pixels.

Rejected and invalidated joins are excluded. Accepted and deferred joins
remain hypotheses. Unplaced fragments and disconnected components are
allowed. Cycle consistency is enforced by composing poses along a maximum
spanning tree per connected component, so every placed fragment reaches the
shared page frame through exactly one path from the anchor.

The assembly run, assemblies, poses, screening events, and a proposed status
event per stored assembly are persisted, so ``prw decide``, ``prw export``,
and ``prw export-verify`` succeed. Every assembly stays epistemic class
``hypothesis``.

This module does not import the benchmark generator or the recall writers,
and it does not read a BenchmarkLabel store.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from prw.assemblies import assembly_store_row, transform_store_row
from prw.frames import CoordinateFrame
from prw.identity import ABSENT, content_id
from prw.joins import JoinHypothesis, RigidTransform
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.provenance import (
    AlgorithmRun,
    AssemblyContent,
    Placement,
    ProvenanceEnvelope,
    Score,
    StatusEvent,
    run_id_inputs,
)
from prw.schema import StoreError
from prw.store import ProjectStore

ALGORITHM_NAME = "rigid_assembly_search_pixel"
ALGORITHM_VERSION = "1"
SCORE_NAME = "signed_join_contribution_sum"
SEARCH_STRATEGY = "maximum_spanning_tree_per_component"
BREAK_EVEN_SCORE = -math.log(2.0)
_REJECTED = frozenset({"rejected", "rejected-via-ValidationDecision", "invalidated"})
_CONTESTED_JOIN = frozenset({"rejected", "rejected-via-ValidationDecision"})

type Point = tuple[float, float]
type Pose = tuple[float, float, float]  # (rotation, tx, ty)


# ---------------------------------------------------------------------------
# Pose algebra (rigid composition in one shared pixel frame)
# ---------------------------------------------------------------------------


def _compose(outer: Pose, inner: Pose) -> Pose:
    """Return the pose ``outer ∘ inner`` (apply ``inner`` first, then ``outer``)."""
    r_outer, tx_outer, ty_outer = outer
    r_inner, tx_inner, ty_inner = inner
    rotation = _wrap(r_outer + r_inner)
    cosine = math.cos(r_outer)
    sine = math.sin(r_outer)
    tx = cosine * tx_inner - sine * ty_inner + tx_outer
    ty = sine * tx_inner + cosine * ty_inner + ty_outer
    return (rotation, _canonical(tx), _canonical(ty))


def _invert(pose: Pose) -> Pose:
    """Return the inverse rigid pose."""
    rotation, tx, ty = pose
    inv_rotation = _wrap(-rotation)
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    inv_tx = -(cosine * tx + sine * ty)
    inv_ty = -(-sine * tx + cosine * ty)
    return (inv_rotation, _canonical(inv_tx), _canonical(inv_ty))


def _wrap(radians: float) -> float:
    value = math.atan2(math.sin(radians), math.cos(radians))
    return 0.0 if value == 0.0 else value


def _canonical(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _apply(pose: Pose, point: Point) -> Point:
    rotation, tx, ty = pose
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    return (
        _canonical(cosine * point[0] - sine * point[1] + tx),
        _canonical(sine * point[0] + cosine * point[1] + ty),
    )


# ---------------------------------------------------------------------------
# Polygon overlap in pixels (rasterized, bounded grid)
# ---------------------------------------------------------------------------


def _signed_area(polygon: Sequence[Point]) -> float:
    total = 0.0
    count = len(polygon)
    for index, point in enumerate(polygon):
        nxt = polygon[(index + 1) % count]
        total += point[0] * nxt[1] - nxt[0] * point[1]
    return total / 2.0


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


def _overlap_area_px(
    moved_a: Sequence[Point],
    outline_b: Sequence[Point],
    max_cells: int = 64,
) -> float:
    """Return the intersection area of two polygons in square pixels.

    Grid sampling restricted to the bounding-box intersection, capped at
    ``max_cells`` per axis. Boundary contact yields zero area.
    """
    if len(moved_a) < 3 or len(outline_b) < 3:
        return 0.0
    a_min_x = min(p[0] for p in moved_a)
    a_max_x = max(p[0] for p in moved_a)
    a_min_y = min(p[1] for p in moved_a)
    a_max_y = max(p[1] for p in moved_a)
    b_min_x = min(p[0] for p in outline_b)
    b_max_x = max(p[0] for p in outline_b)
    b_min_y = min(p[1] for p in outline_b)
    b_max_y = max(p[1] for p in outline_b)
    int_min_x = max(a_min_x, b_min_x)
    int_max_x = min(a_max_x, b_max_x)
    int_min_y = max(a_min_y, b_min_y)
    int_max_y = min(a_max_y, b_max_y)
    if int_min_x >= int_max_x or int_min_y >= int_max_y:
        return 0.0
    width = int_max_x - int_min_x
    height = int_max_y - int_min_y
    grid_x = min(max_cells, max(1, math.ceil(width)))
    grid_y = min(max_cells, max(1, math.ceil(height)))
    cell_width = width / grid_x
    cell_height = height / grid_y
    cell_area = cell_width * cell_height
    count = 0
    for i in range(grid_x):
        x = int_min_x + (i + 0.5) * cell_width
        for j in range(grid_y):
            y = int_min_y + (j + 0.5) * cell_height
            if _point_in_polygon((x, y), moved_a) and _point_in_polygon(
                (x, y), outline_b
            ):
                count += 1
    return count * cell_area


# ---------------------------------------------------------------------------
# Stored-input loading (pixel space, no calibration required)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PixelFragmentOutline:
    """One fragment outline in its ``source_pixels`` frame."""

    fragment: Fragment
    frame: CoordinateFrame
    outline: FragmentOutlineRevision

    def __post_init__(self) -> None:
        if not isinstance(self.fragment, Fragment):
            raise TypeError("An outline pool entry cites a Fragment.")
        if not isinstance(self.frame, CoordinateFrame):
            raise TypeError("The outline frame is a CoordinateFrame.")
        if not isinstance(self.outline, FragmentOutlineRevision):
            raise TypeError("The outline is a FragmentOutlineRevision.")
        if self.frame.kind != "source_pixels" or self.frame.unit != "px":
            raise ValueError("A pixel outline cites a source_pixels frame.")
        if self.outline.fragment_id != self.fragment.id:
            raise ValueError("The outline cites that fragment.")
        if self.outline.frame_id != self.frame.id:
            raise ValueError("The outline cites its coordinate frame.")


@dataclass(frozen=True, slots=True)
class StoredPixelInputs:
    """The stored evidence one pixel-space assembly search runs on."""

    joins: tuple[JoinHypothesis, ...]
    transforms: tuple[RigidTransform, ...]
    runs: tuple[AlgorithmRun, ...]
    events: tuple[StatusEvent, ...]
    outlines: tuple[PixelFragmentOutline, ...]


def _row_uuid(row: dict[str, object], field: str) -> uuid.UUID:
    value = row.get(field)
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        raise StoreError(f"A stored row field {field} is a UUID.")
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise StoreError(f"A stored row field {field} is a UUID.") from exc


def _row_uuid_or_none(row: dict[str, object], field: str) -> uuid.UUID | None:
    if field not in row:
        return None
    return _row_uuid(row, field)


def _row_str(row: dict[str, object], field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str):
        raise StoreError(f"A stored row field {field} is text.")
    return value


def _row_float(row: dict[str, object], field: str) -> float:
    value = row.get(field)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise StoreError(f"A stored row field {field} is a number.")
    return float(value)


def _row_uuid_list(row: dict[str, object], field: str) -> tuple[uuid.UUID, ...]:
    value = row.get(field)
    if value is None:
        return ()
    if not isinstance(value, list):
        raise StoreError(f"A stored row field {field} is an array.")
    result: list[uuid.UUID] = []
    for item in value:
        if not isinstance(item, str):
            raise StoreError(f"A stored row field {field} is an array of UUIDs.")
        try:
            result.append(uuid.UUID(item))
        except ValueError as exc:
            raise StoreError(
                f"A stored row field {field} is an array of UUIDs."
            ) from exc
    return tuple(result)


def _load_envelope(store: ProjectStore, envelope_id: uuid.UUID) -> ProvenanceEnvelope:
    row = store.fetch("provenance_envelope", str(envelope_id))
    if row is None:
        raise StoreError("A cited provenance envelope is missing.")
    raw_blob = row.get("parameter_blob")
    if not isinstance(raw_blob, str):
        raise StoreError("A stored envelope parameter_blob is text.")
    parameters = json.loads(raw_blob)
    raw_seed = row.get("random_seed")
    random_seed: int | None = None
    if raw_seed is not None:
        if isinstance(raw_seed, bool) or not isinstance(raw_seed, int):
            raise StoreError("A stored envelope random_seed is an integer.")
        random_seed = int(raw_seed)
    raw_hashes = row.get("source_hashes")
    hashes = json.loads(raw_hashes) if isinstance(raw_hashes, str) else raw_hashes
    if not isinstance(hashes, list):
        raise StoreError("A stored envelope source_hashes is an array.")
    return ProvenanceEnvelope.create(
        source_hashes=tuple(str(item) for item in hashes),
        parameters=parameters,
        algorithm_name=_row_str(row, "algorithm_name"),
        algorithm_version=_row_str(row, "algorithm_version"),
        code_version=_row_str(row, "code_version"),
        decoder_name=_row_str(row, "decoder_name"),
        decoder_version=_row_str(row, "decoder_version"),
        model_hash=_row_str(row, "model_hash"),
        random_seed=random_seed,
    )


def _load_run(store: ProjectStore, run_id: uuid.UUID) -> AlgorithmRun:
    row = store.fetch("algorithm_run", str(run_id))
    if row is None:
        raise StoreError("A cited algorithm run is missing.")
    envelope = _load_envelope(store, _row_uuid(row, "provenance_id"))
    attempt_id = _row_uuid_or_none(row, "attempt_id")
    status = _row_str(row, "status")
    if status not in ("completed", "cancelled", "failed"):
        raise StoreError("A stored run status is completed, cancelled, or failed.")
    return AlgorithmRun.create(
        envelope,
        status=status,  # type: ignore[arg-type]
        started_at=_row_str(row, "started_at"),
        attempt_id=attempt_id,
        join_ids=_row_uuid_list(row, "join_ids"),
        assembly_ids=_row_uuid_list(row, "assembly_ids"),
        reading_ids=_row_uuid_list(row, "reading_ids"),
        line_ids=_row_uuid_list(row, "line_ids"),
        line_order_ids=_row_uuid_list(row, "line_order_ids"),
    )


def _load_frame(store: ProjectStore, frame_id: uuid.UUID) -> CoordinateFrame:
    row = store.fetch("coordinate_frame", str(frame_id))
    if row is None:
        raise StoreError("A cited coordinate frame is missing.")
    origin = row.get("origin")
    if not isinstance(origin, list | tuple) or len(origin) != 2:
        raise StoreError("A stored frame origin is a coordinate pair.")
    kind = _row_str(row, "kind")
    if kind == "source_pixels":
        return CoordinateFrame.source_pixels(owner_id=_row_uuid(row, "owner_id"))
    if kind == "page_global_mm":
        return CoordinateFrame.page_global_mm(owner_id=_row_uuid(row, "owner_id"))
    establishing = _row_uuid_or_none(row, "establishing_outline_revision_id")
    if kind == "fragment_local_mm":
        if establishing is None:
            raise StoreError("A fragment_local_mm frame cites its outline.")
        return CoordinateFrame(
            kind="fragment_local_mm",
            origin_description=_row_str(row, "origin_description"),
            axis_x_direction=_row_str(row, "axis_x_direction"),
            axis_y_direction=_row_str(row, "axis_y_direction"),
            unit=_row_str(row, "unit"),  # type: ignore[arg-type]
            owner_id=_row_uuid(row, "owner_id"),
            origin=(float(origin[0]), float(origin[1])),
            establishing_outline_revision_id=establishing,
            id=_row_uuid(row, "id"),
        )
    raise StoreError("A stored frame kind is unknown.")


def _load_fragment(store: ProjectStore, fragment_id: uuid.UUID) -> Fragment:
    row = store.fetch("fragment", str(fragment_id))
    if row is None:
        raise StoreError("A cited fragment is missing.")
    return Fragment(
        project_id=_row_uuid(row, "project_id"),
        label=_row_str(row, "label"),
        identification_status=_row_str(row, "identification_status"),  # type: ignore[arg-type]
        id=_row_uuid(row, "id"),
    )


def _load_outline_revision(
    store: ProjectStore, outline_id: uuid.UUID
) -> FragmentOutlineRevision:
    row = store.fetch("fragment_outline_revision", str(outline_id))
    if row is None:
        raise StoreError("A cited outline revision is missing.")
    polygon_raw = row.get("polygon")
    if not isinstance(polygon_raw, list):
        raise StoreError("A stored outline polygon is an array.")
    polygon = tuple(
        (float(point[0]), float(point[1]))
        for point in polygon_raw
        if isinstance(point, list | tuple) and len(point) == 2
    )
    return FragmentOutlineRevision(
        fragment_id=_row_uuid(row, "fragment_id"),
        frame_id=_row_uuid(row, "frame_id"),
        polygon=polygon,
        producer=_row_str(row, "producer"),  # type: ignore[arg-type]
        run_id=_row_uuid_or_none(row, "run_id"),
        epistemic_class="interpretation",
        provenance_id=_row_uuid_or_none(row, "provenance_id"),
        supersedes_id=_row_uuid_or_none(row, "supersedes_id"),
        id=_row_uuid(row, "id"),
        operator_id=(_row_str(row, "operator_id") if "operator_id" in row else None),
        session_id=(_row_str(row, "session_id") if "session_id" in row else None),
    )


def _load_transform(store: ProjectStore, transform_id: uuid.UUID) -> RigidTransform:
    row = store.fetch("rigid_transform", str(transform_id))
    if row is None:
        raise StoreError("A cited rigid transform is missing.")
    return RigidTransform(
        from_frame_id=_row_uuid(row, "from_frame_id"),
        to_frame_id=_row_uuid(row, "to_frame_id"),
        rotation_radians=_row_float(row, "rotation_radians"),
        translation_x=_row_float(row, "translation_x"),
        translation_y=_row_float(row, "translation_y"),
        producer=_row_str(row, "producer"),  # type: ignore[arg-type]
        epistemic_class="hypothesis",
        provenance_id=_row_uuid_or_none(row, "provenance_id"),
        id=_row_uuid(row, "id"),
    )


def _score_channel(value: object) -> Literal["physical", "htr", "language"]:
    if value == "physical":
        return "physical"
    if value == "htr":
        return "htr"
    if value == "language":
        return "language"
    raise StoreError("A stored join score channel is unknown.")


def _load_join(store: ProjectStore, join_id: uuid.UUID) -> JoinHypothesis:
    row = store.fetch("join_hypothesis", str(join_id))
    if row is None:
        raise StoreError("A cited join is missing.")
    scores_raw = row.get("scores")
    if not isinstance(scores_raw, list):
        raise StoreError("A stored join scores is an array.")
    built: list[Score] = []
    for item in scores_raw:
        if not isinstance(item, dict):
            raise StoreError("A stored join score is an object.")
        built.append(
            Score(
                value=float(item["value"]),
                run_id=uuid.UUID(str(item["run_id"])),
                channel=_score_channel(item.get("channel")),
                hypothesis_type="join",
            )
        )
    return JoinHypothesis(
        run_id=_row_uuid(row, "run_id"),
        fragment_a_id=_row_uuid(row, "fragment_a_id"),
        edge_a_id=_row_uuid(row, "edge_a_id"),
        fragment_b_id=_row_uuid(row, "fragment_b_id"),
        edge_b_id=_row_uuid(row, "edge_b_id"),
        transform_id=_row_uuid(row, "transform_id"),
        producer="machine",
        scores=tuple(built),
        provenance_id=_row_uuid(row, "provenance_id"),
        epistemic_class="hypothesis",
        id=_row_uuid(row, "id"),
    )


def _load_status_events(store: ProjectStore) -> tuple[StatusEvent, ...]:
    events: list[StatusEvent] = []
    for row in store.list_rows("status_event"):
        events.append(
            StatusEvent(
                id=_row_uuid(row, "id"),
                target_id=_row_uuid(row, "target_id"),
                status=_row_str(row, "status"),  # type: ignore[arg-type]
                recorded_at=_row_str(row, "recorded_at"),
                actor=_row_str(row, "actor"),
            )
        )
    return tuple(events)


def _latest_status(events: Sequence[StatusEvent]) -> dict[uuid.UUID, str]:
    latest: dict[uuid.UUID, str] = {}
    for event in events:
        latest[event.target_id] = event.status
    return latest


def load_stored_inputs_pixel(store: ProjectStore) -> StoredPixelInputs:
    """Read joins, poses, runs, events, and pixel outlines.

    Joins whose current status is rejected, rejected-via-ValidationDecision,
    or invalidated are excluded. Accepted and deferred joins remain
    hypotheses. No calibration observation is required and none is invented.
    Outlines are read in their ``source_pixels`` frames.
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("Stored assembly inputs are read from a ProjectStore.")
    events = _load_status_events(store)
    status = _latest_status(events)
    joins: list[JoinHypothesis] = []
    transforms: list[RigidTransform] = []
    runs: dict[uuid.UUID, AlgorithmRun] = {}
    for row in store.list_rows("join_hypothesis"):
        join = _load_join(store, _row_uuid(row, "id"))
        current = status.get(join.id)
        if current is not None and current in _REJECTED:
            continue
        joins.append(join)
        transforms.append(_load_transform(store, join.transform_id))
        if join.run_id not in runs:
            runs[join.run_id] = _load_run(store, join.run_id)
    outlines: list[PixelFragmentOutline] = []
    seen_fragments: set[uuid.UUID] = set()
    for row in store.list_rows("fragment_outline_revision"):
        outline = _load_outline_revision(store, _row_uuid(row, "id"))
        frame = _load_frame(store, outline.frame_id)
        if frame.kind != "source_pixels":
            continue
        fragment = _load_fragment(store, outline.fragment_id)
        if fragment.id in seen_fragments:
            continue
        outlines.append(
            PixelFragmentOutline(fragment=fragment, frame=frame, outline=outline)
        )
        seen_fragments.add(fragment.id)
    return StoredPixelInputs(
        joins=tuple(joins),
        transforms=tuple(transforms),
        runs=tuple(runs.values()),
        events=events,
        outlines=tuple(outlines),
    )


# ---------------------------------------------------------------------------
# Pixel-space assembly search
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PixelAssemblySearch:
    """One completed ``rigid_assembly_search_pixel`` run."""

    run: AlgorithmRun
    assemblies: tuple[AssemblyContent, ...]
    poses: tuple[RigidTransform, ...]
    proposed: tuple[StatusEvent, ...]
    contested: tuple[StatusEvent, ...]


@dataclass(frozen=True, slots=True)
class FailedPixelAssemblySearch:
    """A failed pixel assembly search. No assembly is stored."""

    run: AlgorithmRun


def _join_pose(transform: RigidTransform) -> Pose:
    return (
        transform.rotation_radians,
        transform.translation_x,
        transform.translation_y,
    )


def _build_pixel_pose(
    *,
    from_frame_id: uuid.UUID,
    to_frame_id: uuid.UUID,
    pose: Pose,
    provenance_id: uuid.UUID,
) -> RigidTransform:
    """Build a placement RigidTransform between two ``source_pixels`` frames.

    Unlike ``prw.assemblies.placement_pose`` (which enforces
    ``fragment_local_mm`` to ``page_global_mm``), this builds a pixel-space
    placement directly. The epistemic class is ``hypothesis`` and the
    producer is ``machine``. The id is the UUIDv5 over the canonical content.
    """
    rotation, tx, ty = pose
    content: dict[str, Any] = {
        "from_frame_id": from_frame_id,
        "to_frame_id": to_frame_id,
        "rotation_radians": _canonical(rotation),
        "translation_x": _canonical(tx),
        "translation_y": _canonical(ty),
        "producer": "machine",
        "epistemic_class": "hypothesis",
        "provenance_id": provenance_id,
    }
    return RigidTransform(
        from_frame_id=from_frame_id,
        to_frame_id=to_frame_id,
        rotation_radians=_canonical(rotation),
        translation_x=_canonical(tx),
        translation_y=_canonical(ty),
        producer="machine",
        epistemic_class="hypothesis",
        provenance_id=provenance_id,
        id=content_id(content),
    )


def _union_find_root(parent: dict[uuid.UUID, uuid.UUID], x: uuid.UUID) -> uuid.UUID:
    """Return the union-find root of ``x`` with path compression."""
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


def _assemble_same_frame(
    inputs: StoredPixelInputs,
    *,
    envelope: ProvenanceEnvelope,
    run_id: uuid.UUID,
    page_frame: CoordinateFrame,
    page_frame_id: uuid.UUID,
    recorded_at: str,
    admitted_joins: list[tuple[JoinHypothesis, RigidTransform, float]],
    all_fragment_ids: list[uuid.UUID],
    n: int | None,
) -> PixelAssemblySearch:
    """Assemble fragments that share one ``source_pixels`` frame.

    A sheet split produces outlines that all cite the sheet's single
    ``source_pixels`` frame. The scan already positions the fragments
    relative to each other, so each fragment is placed at its observed
    position, translated so the minimum corner of the union sits at
    ``(0, 0)`` in the page frame. The placement pose is a pure translation
    (zero rotation) from the shared frame to the page frame. No pose
    composition and no millimetre scale is involved.
    """
    outline_by_fragment: dict[uuid.UUID, PixelFragmentOutline] = {
        item.fragment.id: item for item in inputs.outlines
    }
    shared_frame = inputs.outlines[0].frame

    # Compute the union bounding box and the normalization translation.
    all_points = [point for item in inputs.outlines for point in item.outline.polygon]
    min_x = min(p[0] for p in all_points)
    min_y = min(p[1] for p in all_points)
    norm_tx = _canonical(-min_x)
    norm_ty = _canonical(-min_y)

    # Build one placement pose per fragment: pure translation by the
    # normalization offset, from the shared frame to the page frame.
    all_poses: list[RigidTransform] = []
    placements: list[Placement] = []
    for fid in all_fragment_ids:
        outline = outline_by_fragment.get(fid)
        if outline is None:
            continue
        placement_transform = _build_pixel_pose(
            from_frame_id=shared_frame.id,
            to_frame_id=page_frame.id,
            pose=(0.0, norm_tx, norm_ty),
            provenance_id=envelope.id,
        )
        all_poses.append(placement_transform)
        placements.append(
            Placement(
                fragment_id=fid,
                outline_revision_id=outline.outline.id,
                transform_id=placement_transform.id,
            )
        )

    if not placements:
        run = AlgorithmRun.create(
            envelope, status="completed", started_at=recorded_at, assembly_ids=()
        )
        return PixelAssemblySearch(
            run=run, assemblies=(), poses=(), proposed=(), contested=()
        )

    # Score: sum of signed join contributions over admitted joins whose
    # both fragments are placed.
    placed_ids = {p.fragment_id for p in placements}
    score_total = sum(
        score - BREAK_EVEN_SCORE
        for join, _transform, score in admitted_joins
        if join.fragment_a_id in placed_ids and join.fragment_b_id in placed_ids
    )
    member_join_ids = tuple(
        sorted(
            (
                join.id
                for join, _transform, _score in admitted_joins
                if join.fragment_a_id in placed_ids and join.fragment_b_id in placed_ids
            ),
            key=str,
        )
    )
    unplaced = tuple(fid for fid in all_fragment_ids if fid not in placed_ids)
    assembly_score = Score(
        value=round(score_total, 12),
        run_id=run_id,
        channel="physical",
        hypothesis_type="assembly",
    )
    assembly = AssemblyContent.create(
        page_frame_id=page_frame_id,
        producer="machine",
        unplaced_fragment_ids=unplaced,
        join_ids=member_join_ids,
        placements=tuple(placements),
        scores=(assembly_score,),
        provenance_id=envelope.id,
        run_id=run_id,
    )

    assemblies = [assembly]
    if n is not None and n >= 1:
        assemblies = assemblies[:n]

    run = AlgorithmRun.create(
        envelope,
        status="completed",
        started_at=recorded_at,
        assembly_ids=tuple(item.id for item in assemblies),
    )
    proposed_events = [
        StatusEvent(
            id=uuid.uuid4(),
            target_id=item.id,
            status="proposed",
            recorded_at=recorded_at,
            actor=str(run.id),
        )
        for item in assemblies
    ]
    return PixelAssemblySearch(
        run=run,
        assemblies=tuple(assemblies),
        poses=tuple(all_poses),
        proposed=tuple(proposed_events),
        contested=(),
    )


def run_pixel_assembly(
    inputs: StoredPixelInputs,
    *,
    page_frame: CoordinateFrame,
    page_frame_id: uuid.UUID,
    code_version: str,
    recorded_at: str,
    n: int | None = None,
    overlap_tolerance_px2: float = 1.0,
) -> PixelAssemblySearch | FailedPixelAssemblySearch:
    """Run the pixel-space assembly search on stored evidence.

    Builds a fragment graph from the admitted joins, finds a maximum spanning
    tree per connected component (edge weight is the join's stored physical
    score), roots each tree at the least-id fragment, and composes poses
    along tree edges into the shared pixel page frame. Pairwise overlap
    above ``overlap_tolerance_px2`` square pixels drops the assembly.
    """
    if page_frame.kind != "source_pixels" or page_frame.unit != "px":
        raise ValueError("The pixel page frame is source_pixels with unit px.")
    if not isinstance(code_version, str) or code_version == "":
        raise ValueError("code_version is required.")

    # Index outlines and transforms.
    outline_by_fragment: dict[uuid.UUID, PixelFragmentOutline] = {
        item.fragment.id: item for item in inputs.outlines
    }
    transform_by_id: dict[uuid.UUID, RigidTransform] = {
        transform.id: transform for transform in inputs.transforms
    }
    status = _latest_status(inputs.events)

    # Admitted joins: both fragments have pixel outlines, join not rejected.
    admitted_joins: list[tuple[JoinHypothesis, RigidTransform, float]] = []
    for join in inputs.joins:
        current = status.get(join.id)
        if current is not None and current in _REJECTED:
            continue
        if join.fragment_a_id not in outline_by_fragment:
            continue
        if join.fragment_b_id not in outline_by_fragment:
            continue
        transform = transform_by_id.get(join.transform_id)
        if transform is None:
            continue
        physical = next((s.value for s in join.scores if s.channel == "physical"), None)
        if physical is None:
            continue
        admitted_joins.append((join, transform, float(physical)))

    all_fragment_ids = sorted((item.fragment.id for item in inputs.outlines), key=str)

    # Build the parameter blob and envelope.
    source_hashes = sorted(
        {digest for run in inputs.runs for digest in run.provenance.source_hashes}
    )
    parameters: dict[str, object] = {
        "algorithm": ALGORITHM_NAME,
        "break_even_score": BREAK_EVEN_SCORE,
        "calibration": "absent",
        "length_unit": "px",
        "overlap_tolerance_px2": overlap_tolerance_px2,
        "score": SCORE_NAME,
        "search_strategy": SEARCH_STRATEGY,
        "admitted_join_count": len(admitted_joins),
        "fragment_ids": [str(fid) for fid in all_fragment_ids],
        "join_ids": sorted(str(join.id) for join, _t, _s in admitted_joins),
        "page_frame_id": str(page_frame_id),
        "page_frame_kind": "source_pixels",
        "page_frame_unit": "px",
        "warp_shrinkage_limitation": "no_validated_deformation_model",
    }
    if n is not None:
        parameters["n"] = n
    envelope = ProvenanceEnvelope.create(
        source_hashes=tuple(source_hashes),
        parameters=parameters,
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=ABSENT,
        decoder_version=ABSENT,
    )
    run_id = content_id(run_id_inputs(envelope, "completed", None))

    if not admitted_joins:
        run = AlgorithmRun.create(
            envelope,
            status="completed",
            started_at=recorded_at,
            assembly_ids=(),
        )
        return PixelAssemblySearch(
            run=run, assemblies=(), poses=(), proposed=(), contested=()
        )

    # Same-frame case: every outline cites the one shared source_pixels
    # frame (a sheet split). The scan already positions the fragments
    # relative to each other, so the assembly places each fragment at its
    # observed position, normalized so the minimum corner sits at (0, 0).
    # The joins still provide hypothesis-level adjacency evidence; the
    # geometric positions come from the observed scan, not from pose
    # composition. No millimetre scale is invented.
    frame_ids = {item.frame.id for item in inputs.outlines}
    if len(frame_ids) == 1:
        return _assemble_same_frame(
            inputs,
            envelope=envelope,
            run_id=run_id,
            page_frame=page_frame,
            page_frame_id=page_frame_id,
            recorded_at=recorded_at,
            admitted_joins=admitted_joins,
            all_fragment_ids=all_fragment_ids,
            n=n,
        )

    # Build adjacency: fragment -> list of (neighbor, join, transform, score).
    type _AdjEntry = tuple[uuid.UUID, JoinHypothesis, RigidTransform, float]
    adjacency: dict[uuid.UUID, list[_AdjEntry]] = {fid: [] for fid in all_fragment_ids}
    for join, transform, score in admitted_joins:
        adjacency[join.fragment_a_id].append(
            (join.fragment_b_id, join, transform, score)
        )
        adjacency[join.fragment_b_id].append(
            (join.fragment_a_id, join, transform, score)
        )

    # Find connected components (BFS, deterministic order).
    visited: set[uuid.UUID] = set()
    components: list[list[uuid.UUID]] = []
    for fid in all_fragment_ids:
        if fid in visited:
            continue
        component: list[uuid.UUID] = []
        queue = [fid]
        visited.add(fid)
        while queue:
            current_fid = queue.pop(0)
            component.append(current_fid)
            for neighbor, _j, _t, _s in sorted(
                adjacency[current_fid], key=lambda item: str(item[0])
            ):
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append(neighbor)
        components.append(sorted(component, key=str))

    # For each component with at least one join, build a maximum spanning
    # tree and compose poses. Components without joins yield no assembly.
    assemblies: list[AssemblyContent] = []
    all_poses: list[RigidTransform] = []
    proposed_events: list[StatusEvent] = []
    contested_events: list[StatusEvent] = []

    for component in components:
        if len(component) < 2:
            continue
        component_set = set(component)
        # Kruskal: sort component joins by score descending, then join id.
        component_joins = [
            (join, transform, score)
            for join, transform, score in admitted_joins
            if join.fragment_a_id in component_set
            and join.fragment_b_id in component_set
        ]
        component_joins.sort(key=lambda item: (-item[2], str(item[0].id)))

        # Union-find for Kruskal.
        parent: dict[uuid.UUID, uuid.UUID] = {fid: fid for fid in component}

        tree_edges: list[
            tuple[uuid.UUID, uuid.UUID, JoinHypothesis, RigidTransform, float]
        ] = []
        for join, transform, score in component_joins:
            root_a = _union_find_root(parent, join.fragment_a_id)
            root_b = _union_find_root(parent, join.fragment_b_id)
            if root_a != root_b:
                parent[root_a] = root_b
                tree_edges.append(
                    (join.fragment_a_id, join.fragment_b_id, join, transform, score)
                )

        if not tree_edges:
            continue

        # Root the tree at the least-id fragment. BFS to compose poses.
        anchor = component[0]  # already sorted by str
        # Build tree adjacency.
        tree_adj: dict[uuid.UUID, list[tuple[uuid.UUID, Pose, bool]]] = {
            fid: [] for fid in component
        }
        for frag_a, frag_b, _join, transform, _score in tree_edges:
            pose = _join_pose(transform)
            # The join transform maps A's frame onto B's frame.
            # page_B ∘ join = page_A, so page_B = page_A ∘ join^-1.
            # From A to B: to go from A's page pose to B's page pose,
            # apply the inverse of the join transform.
            tree_adj[frag_a].append((frag_b, _invert(pose), False))
            tree_adj[frag_b].append((frag_a, pose, True))

        # BFS from anchor, composing poses.
        page_poses: dict[uuid.UUID, Pose] = {anchor: (0.0, 0.0, 0.0)}
        queue = [anchor]
        while queue:
            current_fid = queue.pop(0)
            current_pose = page_poses[current_fid]
            for neighbor, edge_pose, _forward in sorted(
                tree_adj[current_fid], key=lambda item: str(item[0])
            ):
                if neighbor in page_poses:
                    continue
                page_poses[neighbor] = _compose(current_pose, edge_pose)
                queue.append(neighbor)

        # Check pairwise overlap among placed fragments.
        placed_ids = sorted(page_poses.keys(), key=str)
        overlap_ok = True
        for i, fid_a in enumerate(placed_ids):
            if not overlap_ok:
                break
            outline_a = outline_by_fragment.get(fid_a)
            if outline_a is None:
                continue
            pose_a = page_poses[fid_a]
            moved_a = tuple(
                _apply(pose_a, point) for point in outline_a.outline.polygon
            )
            for fid_b in placed_ids[i + 1 :]:
                outline_b = outline_by_fragment.get(fid_b)
                if outline_b is None:
                    continue
                pose_b = page_poses[fid_b]
                moved_b = tuple(
                    _apply(pose_b, point) for point in outline_b.outline.polygon
                )
                overlap = _overlap_area_px(moved_a, moved_b)
                if overlap > overlap_tolerance_px2:
                    overlap_ok = False
                    break
        if not overlap_ok:
            continue

        # Build placement poses and the assembly.
        member_join_ids = tuple(sorted((edge[2].id for edge in tree_edges), key=str))
        score_total = sum(
            score - BREAK_EVEN_SCORE for _a, _b, _j, _t, score in tree_edges
        )
        placements: list[Placement] = []
        for fid in placed_ids:
            outline = outline_by_fragment[fid]
            pose = page_poses[fid]
            placement_transform = _build_pixel_pose(
                from_frame_id=outline.frame.id,
                to_frame_id=page_frame.id,
                pose=pose,
                provenance_id=envelope.id,
            )
            all_poses.append(placement_transform)
            placements.append(
                Placement(
                    fragment_id=fid,
                    outline_revision_id=outline.outline.id,
                    transform_id=placement_transform.id,
                )
            )

        unplaced = tuple(fid for fid in all_fragment_ids if fid not in page_poses)
        assembly_score = Score(
            value=round(score_total, 12),
            run_id=run_id,
            channel="physical",
            hypothesis_type="assembly",
        )
        assembly = AssemblyContent.create(
            page_frame_id=page_frame_id,
            producer="machine",
            unplaced_fragment_ids=unplaced,
            join_ids=member_join_ids,
            placements=tuple(placements),
            scores=(assembly_score,),
            provenance_id=envelope.id,
            run_id=run_id,
        )
        assemblies.append(assembly)

    # Sort assemblies by score descending, then id ascending.
    assemblies.sort(key=lambda a: (-float(a.scores[0].value), a.id.bytes))
    if n is not None and n >= 1:
        assemblies = assemblies[:n]

    # Check contested: any member join currently rejected.
    for assembly in assemblies:
        for join_id in assembly.join_ids:
            if status.get(join_id) in _CONTESTED_JOIN:
                contested_events.append(
                    StatusEvent(
                        id=uuid.uuid4(),
                        target_id=assembly.id,
                        status="contested",
                        recorded_at=recorded_at,
                        actor=str(run_id),
                    )
                )
                break

    run = AlgorithmRun.create(
        envelope,
        status="completed",
        started_at=recorded_at,
        assembly_ids=tuple(assembly.id for assembly in assemblies),
    )
    proposed_events = [
        StatusEvent(
            id=uuid.uuid4(),
            target_id=assembly.id,
            status="proposed",
            recorded_at=recorded_at,
            actor=str(run.id),
        )
        for assembly in assemblies
    ]
    return PixelAssemblySearch(
        run=run,
        assemblies=tuple(assemblies),
        poses=tuple(all_poses),
        proposed=tuple(proposed_events),
        contested=tuple(contested_events),
    )


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def write_stored_pixel_assembly(
    store: ProjectStore,
    result: PixelAssemblySearch,
    page_frame: CoordinateFrame,
    page_frame_id: uuid.UUID,
    *,
    min_width_px: float,
    max_width_px: float,
    min_height_px: float,
    max_height_px: float,
) -> None:
    """Persist the pixel assembly run, assemblies, poses, and status.

    The ``page_frame`` row stores pixel bounds in its historical
    mm-suffixed columns; the cited coordinate frame's ``unit`` (``px``) and
    the run parameter blob's ``length_unit`` (``px``) are the authoritative
    semantic indicators. See ADR-0029.
    """
    # Store the pixel page coordinate frame.
    store.insert(
        "coordinate_frame",
        {"id": page_frame.id, **page_frame.content_mapping()},
    )
    # Store the page_frame row with pixel bounds.
    page_content = {
        "frame_id": page_frame.id,
        "min_width_mm": min_width_px,
        "max_width_mm": max_width_px,
        "min_height_mm": min_height_px,
        "max_height_mm": max_height_px,
    }
    page_row_id = content_id(page_content)
    store.insert("page_frame", {"id": page_row_id, **page_content})

    envelope = result.run.provenance
    store.insert(
        "provenance_envelope",
        {"id": envelope.id, **envelope.content_mapping()},
    )
    run_row: dict[str, object] = {
        "id": result.run.id,
        "provenance_id": envelope.id,
        "join_ids": list(result.run.join_ids),
        "assembly_ids": list(result.run.assembly_ids),
        "reading_ids": list(result.run.reading_ids),
        "line_ids": list(result.run.line_ids),
        "line_order_ids": list(result.run.line_order_ids),
        "status": result.run.status,
        "started_at": result.run.started_at,
    }
    if result.run.attempt_id is not None:
        run_row["attempt_id"] = result.run.attempt_id
    store.insert("algorithm_run", run_row)
    for pose in result.poses:
        store.insert("rigid_transform", transform_store_row(pose))
    for assembly in result.assemblies:
        store.insert("assembly_hypothesis", assembly_store_row(assembly))
    for status_event in (*result.proposed, *result.contested):
        store.insert(
            "status_event",
            {
                "id": status_event.id,
                "target_id": status_event.target_id,
                "status": status_event.status,
                "recorded_at": status_event.recorded_at,
                "actor": status_event.actor,
            },
        )


def run_stored_assembly_pixel(
    store: ProjectStore,
    *,
    n: int | None,
    min_width_px: float,
    max_width_px: float,
    min_height_px: float,
    max_height_px: float,
    overlap_tolerance_px2: float,
    code_version: str,
    recorded_at: str,
) -> PixelAssemblySearch | FailedPixelAssemblySearch:
    """Run the pixel-space assembly on stored evidence and persist the result.

    The page frame is a ``source_pixels`` coordinate frame owned by a
    project-scoped id derived from the pixel bounds. No calibration is
    required and none is invented.
    """
    inputs = load_stored_inputs_pixel(store)
    page_owner = content_id(
        {
            "kind": "cli-page-pixel",
            "bounds": (
                float(min_width_px),
                float(max_width_px),
                float(min_height_px),
                float(max_height_px),
            ),
        }
    )
    page_frame = CoordinateFrame.source_pixels(owner_id=page_owner)
    page_content = {
        "frame_id": page_frame.id,
        "min_width_mm": float(min_width_px),
        "max_width_mm": float(max_width_px),
        "min_height_mm": float(min_height_px),
        "max_height_mm": float(max_height_px),
    }
    page_frame_id = content_id(page_content)
    result = run_pixel_assembly(
        inputs,
        page_frame=page_frame,
        page_frame_id=page_frame_id,
        code_version=code_version,
        recorded_at=recorded_at,
        n=n,
        overlap_tolerance_px2=overlap_tolerance_px2,
    )
    if isinstance(result, PixelAssemblySearch):
        write_stored_pixel_assembly(
            store,
            result,
            page_frame,
            page_frame_id,
            min_width_px=min_width_px,
            max_width_px=max_width_px,
            min_height_px=min_height_px,
            max_height_px=max_height_px,
        )
    return result
