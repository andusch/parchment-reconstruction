"""In-memory page placements and assembly hypotheses.

``placement_pose`` returns a ``RigidTransform`` whose source is
``fragment_local_mm`` and whose destination is ``page_global_mm``. See
``RigidTransform`` and ``AssemblyHypothesis`` in ``docs/DATA_MODEL.md``.
The pose stores rotation and translation. Its epistemic class is
``hypothesis`` and its producer is ``machine``. The id is a UUIDv5 over
that content. The caller supplies ``provenance_id``. ``RigidTransform.create``
remains the join-pose rule and still accepts only two fragment-local frames.

``AssemblyLog`` stores an ``AssemblyContent`` row and appends its first
``StatusEvent`` in the same write. The content row has no status column.
The event is ``proposed``, or ``rejected`` when the write is a machine
rejection.

These records are internal. They are not a stable public API. The log
does not open a project directory. ``commit_placement_revision`` inserts
into a project the caller already opened. No assembly is searched.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from prw.frames import CoordinateFrame
from prw.identity import content_id
from prw.joins import RigidTransform
from prw.provenance import (
    AssemblyContent,
    Placement,
    StatusEvent,
    StatusStream,
    insert_hypothesis,
)
from prw.store import ProjectStore


def _require_uuid(value: object, label: str) -> uuid.UUID:
    if not isinstance(value, uuid.UUID):
        raise TypeError(f"{label} is a UUID.")
    return value


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{label} is a finite number.")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} is a finite number.")
    return number


def _source_frame(frame: object) -> CoordinateFrame:
    if not isinstance(frame, CoordinateFrame):
        raise TypeError("A placement source is a coordinate frame.")
    if frame.kind != "fragment_local_mm":
        raise ValueError("A placement source is fragment_local_mm.")
    return frame


def _page_frame(frame: object) -> CoordinateFrame:
    if not isinstance(frame, CoordinateFrame):
        raise TypeError("A placement destination is a coordinate frame.")
    if frame.kind != "page_global_mm":
        raise ValueError("A placement destination is page_global_mm.")
    return frame


def placement_pose(
    *,
    from_frame: CoordinateFrame,
    to_frame: CoordinateFrame,
    rotation_radians: object,
    translation_x: object,
    translation_y: object,
    provenance_id: uuid.UUID,
    producer: str = "machine",
    epistemic_class: str = "hypothesis",
) -> RigidTransform:
    """Build a machine placement from a fragment frame into the page frame.

    The source kind is ``fragment_local_mm``. The destination kind is
    ``page_global_mm``. A pixel frame, a fragment-local destination, or a
    page-frame source is rejected. A class other than ``hypothesis`` is
    rejected. A producer other than ``machine`` is rejected. The pose has
    no scale field.
    """
    if epistemic_class != "hypothesis":
        raise ValueError("A placement pose's epistemic class is hypothesis.")
    if producer != "machine":
        raise ValueError("A machine placement has producer machine.")
    stored_from = _source_frame(from_frame)
    stored_to = _page_frame(to_frame)
    stored_rotation = _finite(rotation_radians, "rotation_radians")
    stored_x = _finite(translation_x, "translation_x")
    stored_y = _finite(translation_y, "translation_y")
    stored_provenance = _require_uuid(provenance_id, "provenance_id")
    stored_producer: Literal["machine"] = "machine"
    content: dict[str, Any] = {
        "from_frame_id": stored_from.id,
        "to_frame_id": stored_to.id,
        "rotation_radians": stored_rotation,
        "translation_x": stored_x,
        "translation_y": stored_y,
        "producer": stored_producer,
        "epistemic_class": "hypothesis",
        "provenance_id": stored_provenance,
    }
    return RigidTransform(
        from_frame_id=stored_from.id,
        to_frame_id=stored_to.id,
        rotation_radians=stored_rotation,
        translation_x=stored_x,
        translation_y=stored_y,
        producer=stored_producer,
        epistemic_class="hypothesis",
        provenance_id=stored_provenance,
        id=content_id(content),
    )


def revise_placement(
    earlier: AssemblyContent,
    poses: Mapping[uuid.UUID, RigidTransform],
    *,
    fragment_id: uuid.UUID,
    delta_x: float,
    delta_y: float,
    operator_id: str,
    session_id: str,
) -> tuple[RigidTransform, AssemblyContent]:
    """Write a new human assembly that cites ``earlier``.

    One placed fragment moves by ``delta_x`` and ``delta_y`` in
    ``page_global_mm``. The new pose keeps the earlier rotation and adds
    that translation. The earlier assembly object is not modified. The
    new row has producer ``human``, class ``hypothesis``, no run, and
    ``supersedes_id`` pointing at ``earlier``. A zero move is refused.
    """
    if not isinstance(earlier, AssemblyContent):
        raise TypeError("A placement revision cites an assembly.")
    if not isinstance(poses, Mapping):
        raise TypeError("poses maps a transform id to a rigid pose.")
    stored_fragment = _require_uuid(fragment_id, "fragment_id")
    stored_x = _finite(delta_x, "delta_x")
    stored_y = _finite(delta_y, "delta_y")
    if stored_x == 0.0 and stored_y == 0.0:
        raise ValueError("A placement revision moves the fragment.")
    matches = [
        item for item in earlier.placements if item.fragment_id == stored_fragment
    ]
    if len(matches) != 1:
        raise ValueError("A placement revision moves one placed fragment.")
    current = poses.get(matches[0].transform_id)
    if not isinstance(current, RigidTransform):
        raise ValueError("A placement cites its pose.")
    moved = _moved_pose(current, delta_x=stored_x, delta_y=stored_y)
    if moved.id == current.id:
        raise ValueError("A placement revision moves the fragment.")
    placements = tuple(
        Placement(
            fragment_id=item.fragment_id,
            outline_revision_id=item.outline_revision_id,
            transform_id=(
                moved.id if item.fragment_id == stored_fragment else item.transform_id
            ),
        )
        for item in earlier.placements
    )
    revision = AssemblyContent.create(
        page_frame_id=earlier.page_frame_id,
        producer="human",
        unplaced_fragment_ids=earlier.unplaced_fragment_ids,
        join_ids=earlier.join_ids,
        placements=placements,
        supersedes_id=earlier.id,
        operator_id=operator_id,
        session_id=session_id,
    )
    return moved, revision


def _moved_pose(
    pose: RigidTransform,
    *,
    delta_x: float,
    delta_y: float,
) -> RigidTransform:
    content: dict[str, Any] = {
        "from_frame_id": pose.from_frame_id,
        "to_frame_id": pose.to_frame_id,
        "rotation_radians": pose.rotation_radians,
        "translation_x": pose.translation_x + delta_x,
        "translation_y": pose.translation_y + delta_y,
        "producer": "human",
        "epistemic_class": "hypothesis",
    }
    return RigidTransform(
        from_frame_id=pose.from_frame_id,
        to_frame_id=pose.to_frame_id,
        rotation_radians=pose.rotation_radians,
        translation_x=pose.translation_x + delta_x,
        translation_y=pose.translation_y + delta_y,
        producer="human",
        epistemic_class="hypothesis",
        provenance_id=None,
        id=content_id(content),
    )


def assembly_store_row(assembly: AssemblyContent) -> dict[str, object]:
    """One ``assembly_hypothesis`` row. Absent revision fields stay absent."""
    if not isinstance(assembly, AssemblyContent):
        raise TypeError("An assembly row is an AssemblyContent record.")
    row: dict[str, object] = {
        "id": assembly.id,
        "page_frame_id": assembly.page_frame_id,
        "join_ids": list(assembly.join_ids),
        "placements": [
            {
                "fragment_id": item.fragment_id,
                "outline_revision_id": item.outline_revision_id,
                "transform_id": item.transform_id,
            }
            for item in assembly.placements
        ],
        "unplaced_fragment_ids": list(assembly.unplaced_fragment_ids),
        "producer": assembly.producer,
        "scores": [
            {
                "value": item.value,
                "run_id": item.run_id,
                "channel": item.channel,
                "hypothesis_type": item.hypothesis_type,
            }
            for item in assembly.scores
        ],
    }
    if assembly.run_id is not None:
        row["run_id"] = assembly.run_id
    if assembly.provenance_id is not None:
        row["provenance_id"] = assembly.provenance_id
    if assembly.supersedes_id is not None:
        row["supersedes_id"] = assembly.supersedes_id
        row["operator_id"] = assembly.operator_id
        row["session_id"] = assembly.session_id
    return row


def transform_store_row(pose: RigidTransform) -> dict[str, object]:
    """One ``rigid_transform`` row. A human pose omits ``provenance_id``."""
    if not isinstance(pose, RigidTransform):
        raise TypeError("A pose row is a RigidTransform.")
    row: dict[str, object] = {
        "id": pose.id,
        "from_frame_id": pose.from_frame_id,
        "to_frame_id": pose.to_frame_id,
        "rotation_radians": pose.rotation_radians,
        "translation_x": pose.translation_x,
        "translation_y": pose.translation_y,
        "producer": pose.producer,
        "epistemic_class": pose.epistemic_class,
    }
    if pose.provenance_id is not None:
        row["provenance_id"] = pose.provenance_id
    return row


def commit_placement_revision(
    store: ProjectStore,
    *,
    earlier: AssemblyContent,
    revision: AssemblyContent,
    pose: RigidTransform,
    recorded_at: str,
    actor: str,
    poses: Sequence[RigidTransform] = (),
) -> StatusEvent:
    """Insert the revision beside ``earlier``. Neither row is updated.

    Cited poses are inserted when they are not already stored. The same
    bytes are a no-op. The revision's first status event is ``proposed``.
    The earlier assembly keeps its own first status event; when it is not
    already stored, one is appended for it in the same write, because a
    stored assembly with no status event is not valid (DATA_MODEL.md,
    StatusEvent).
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("A placement revision is written into a ProjectStore.")
    if revision.supersedes_id != earlier.id:
        raise ValueError("supersedes_id cites the earlier assembly.")
    if pose.producer != "human":
        raise ValueError("A moved pose has producer human.")
    for item in poses:
        store.insert("rigid_transform", transform_store_row(item))
    store.insert("rigid_transform", transform_store_row(pose))
    earlier_status = store.connection.execute(
        'SELECT 1 FROM "status_event" WHERE "target_id" = ? LIMIT 1',
        (str(earlier.id),),
    ).fetchone()
    store.insert("assembly_hypothesis", assembly_store_row(earlier))
    store.insert("assembly_hypothesis", assembly_store_row(revision))
    stream = StatusStream()
    if earlier_status is None:
        earlier_event = insert_hypothesis(
            stream,
            earlier,
            recorded_at=recorded_at,
            actor=actor,
        )
        store.insert(
            "status_event",
            {
                "id": earlier_event.id,
                "target_id": earlier_event.target_id,
                "status": earlier_event.status,
                "recorded_at": earlier_event.recorded_at,
                "actor": earlier_event.actor,
            },
        )
    event = insert_hypothesis(
        stream,
        revision,
        recorded_at=recorded_at,
        actor=actor,
    )
    store.insert(
        "status_event",
        {
            "id": event.id,
            "target_id": event.target_id,
            "status": event.status,
            "recorded_at": event.recorded_at,
            "actor": event.actor,
        },
    )
    return event


class AssemblyLog:
    """Append-only ``AssemblyContent`` rows for a page hypothesis.

    ``insert`` appends the first ``StatusEvent`` in the same write. See
    ``AssemblyHypothesis`` and the insert rule under ``StatusEvent`` in
    ``docs/DATA_MODEL.md``. The content row has no status column.
    """

    def __init__(self) -> None:
        self._rows: list[AssemblyContent] = []

    @property
    def rows(self) -> tuple[AssemblyContent, ...]:
        return tuple(self._rows)

    def by_id(self, assembly_id: uuid.UUID) -> AssemblyContent:
        """Return the stored assembly. The content is the content that was inserted."""
        for row in self._rows:
            if row.id == assembly_id:
                return row
        raise KeyError("No AssemblyContent has that id.")

    def insert(
        self,
        stream: StatusStream,
        assembly: AssemblyContent,
        *,
        recorded_at: str,
        actor: str,
        machine_rejection: bool = False,
    ) -> StatusEvent:
        """Store ``assembly`` and append its first status event in the same write.

        The event is ``proposed``, or ``rejected`` when this write is a machine
        rejection. A second insert of the same id is refused. The assembly
        object is not modified.
        """
        if not isinstance(assembly, AssemblyContent):
            raise TypeError("insert stores an assembly.")
        if any(stored.id == assembly.id for stored in self._rows):
            raise ValueError("An assembly is inserted once.")
        event = insert_hypothesis(
            stream,
            assembly,
            recorded_at=recorded_at,
            actor=actor,
            machine_rejection=machine_rejection,
        )
        self._rows.append(assembly)
        return event
