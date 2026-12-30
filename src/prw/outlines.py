"""In-memory fragment identities and outline revisions.

``Fragment`` and ``FragmentOutlineRevision`` follow ``docs/DATA_MODEL.md``.
A detector outline is epistemic class ``interpretation`` with producer
``machine``. Its id is a UUIDv5 over the run id and the polygon, and
``operator_id`` and ``session_id`` are absent. A human correction of that
outline is a new ``FragmentOutlineRevision`` in the same class with
producer ``human``, as ``docs/adr/0013-human-outline-correction.md``
decides. ``run_id`` is null, there is no machine envelope, and the id is a
UUIDv5 over the fragment id, the superseded revision, the operator, the
session, and the polygon. Inserting a ``FragmentOutlineRevision`` appends
one ``StatusEvent`` in the same write. That event is ``proposed``, unless
the same write is a machine rejection, in which case the event is
``rejected``. The outline row has no status column. A later polygon is a
new row with ``supersedes_id``. The previous row stays.

Inserting a revision that supersedes another appends ``invalidated``, in
that same write, on each ``EdgeArc`` of the superseded revision and on each
join that cites one of those edges. See ``FragmentOutlineRevision`` in
``docs/DATA_MODEL.md``. The edge geometry and the join content stay. A
later rank omits those joins.

These records are internal. They are not a stable public API, and they do
not write a project directory.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from prw.identity import content_id
from prw.joins import EdgeArcLog, JoinHypothesisLog
from prw.provenance import StatusEvent, StatusStream

type Point = tuple[float, float]


def _coordinate(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError("A vertex coordinate is a finite number.")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("A vertex coordinate is a finite number.")
    return number


def _point(value: object) -> Point:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise TypeError("A vertex is an x and a y.")
    if len(value) != 2:
        raise ValueError("A vertex is an x and a y.")
    x, y = value
    return (_coordinate(x), _coordinate(y))


def _polygon(vertices: Sequence[object]) -> tuple[Point, ...]:
    if isinstance(vertices, str | bytes):
        raise TypeError("A polygon is ordered vertices.")
    points = tuple(_point(vertex) for vertex in vertices)
    if len(points) < 3:
        raise ValueError("A polygon has at least three vertices.")
    return points


def _require_uuid(value: object, label: str) -> uuid.UUID:
    if not isinstance(value, uuid.UUID):
        raise TypeError(f"{label} is a UUID.")
    return value


def _require_label(value: object) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError("A fragment label is an opaque label.")
    return value


def _require_identification_status(
    value: object,
) -> Literal["catalogued", "detected", "confirmed"]:
    if value == "catalogued":
        return "catalogued"
    if value == "detected":
        return "detected"
    if value == "confirmed":
        return "confirmed"
    raise ValueError("identification_status is catalogued, detected, or confirmed.")


def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{label} is set on a human outline correction.")
    return value


@dataclass(frozen=True, slots=True)
class Fragment:
    """Identity of one physical piece. The label is not a reconstruction.

    The id is a UUIDv5 over the caller-supplied project id and the opaque
    label. Status is not an id input. See ``Fragment`` in
    ``docs/DATA_MODEL.md``. Only catalogued and confirmed fragments enter
    matching by default. ``Fragment.create`` records a machine-proposed
    fragment as ``detected``.
    """

    project_id: uuid.UUID
    label: str
    identification_status: Literal["catalogued", "detected", "confirmed"]
    id: uuid.UUID

    @classmethod
    def create(cls, *, project_id: uuid.UUID, label: str) -> Fragment:
        """Build a machine-proposed fragment with status ``detected``."""
        return cls._new(
            project_id=project_id,
            label=label,
            identification_status="detected",
        )

    @classmethod
    def catalogued(cls, *, project_id: uuid.UUID, label: str) -> Fragment:
        """Build an inventory fragment with status ``catalogued``.

        The id uses the same project id and opaque label as ``create``.
        See ``Fragment`` in ``docs/DATA_MODEL.md``.
        """
        return cls._new(
            project_id=project_id,
            label=label,
            identification_status="catalogued",
        )

    @classmethod
    def _new(
        cls,
        *,
        project_id: uuid.UUID,
        label: str,
        identification_status: Literal["catalogued", "detected", "confirmed"],
    ) -> Fragment:
        stored_project = _require_uuid(project_id, "project_id")
        stored_label = _require_label(label)
        stored_status = _require_identification_status(identification_status)
        return cls(
            project_id=stored_project,
            label=stored_label,
            identification_status=stored_status,
            id=content_id([stored_project, stored_label]),
        )

    def confirm(self) -> Fragment:
        """Return a reviewed detection with the same id.

        The caller's fragment stays as it was. The returned value has
        ``identification_status`` ``confirmed``. See ``Fragment`` in
        ``docs/DATA_MODEL.md``.
        """
        return replace(self, identification_status="confirmed")

    def id_inputs(self) -> list[Any]:
        """Project id, then the opaque label. Status is not an id input."""
        return [self.project_id, self.label]

    def __post_init__(self) -> None:
        _require_uuid(self.project_id, "project_id")
        _require_label(self.label)
        _require_identification_status(self.identification_status)
        if self.id != content_id(self.id_inputs()):
            raise ValueError("Fragment.id does not match the project id and label.")


@dataclass(frozen=True, slots=True)
class FragmentOutlineRevision:
    """One polygon revision in a named frame.

    See ``FragmentOutlineRevision`` in ``docs/DATA_MODEL.md`` and
    ``docs/adr/0013-human-outline-correction.md``. A detector outline is
    ``interpretation`` with producer ``machine``, a set ``run_id``, and an
    envelope. A human correction is a new row in that same class with
    producer ``human``. The row has no status column.
    """

    fragment_id: uuid.UUID
    frame_id: uuid.UUID
    polygon: tuple[Point, ...]
    producer: Literal["machine", "human"]
    run_id: uuid.UUID | None
    epistemic_class: Literal["interpretation"]
    provenance_id: uuid.UUID | None
    supersedes_id: uuid.UUID | None
    id: uuid.UUID
    operator_id: str | None = None
    session_id: str | None = None

    @classmethod
    def create(
        cls,
        *,
        fragment_id: uuid.UUID,
        frame_id: uuid.UUID,
        polygon: Sequence[object],
        run_id: uuid.UUID,
        provenance_id: uuid.UUID,
        producer: str = "machine",
        epistemic_class: str = "interpretation",
        supersedes_id: uuid.UUID | None = None,
    ) -> FragmentOutlineRevision:
        """Build one immutable machine outline. A different class is rejected."""
        if epistemic_class != "interpretation":
            raise ValueError("A detector outline's epistemic class is interpretation.")
        if producer != "machine":
            raise ValueError("A detector outline has producer machine.")
        stored_fragment = _require_uuid(fragment_id, "fragment_id")
        stored_frame = _require_uuid(frame_id, "frame_id")
        stored_run = _require_uuid(run_id, "run_id")
        stored_provenance = _require_uuid(provenance_id, "provenance_id")
        stored_polygon = _polygon(polygon)
        stored_supersedes = (
            None
            if supersedes_id is None
            else _require_uuid(supersedes_id, "supersedes_id")
        )
        revision_id = content_id([stored_run, stored_polygon])
        if stored_supersedes == revision_id:
            raise ValueError("supersedes_id cites a previous outline revision.")
        return cls(
            fragment_id=stored_fragment,
            frame_id=stored_frame,
            polygon=stored_polygon,
            producer="machine",
            run_id=stored_run,
            epistemic_class="interpretation",
            provenance_id=stored_provenance,
            supersedes_id=stored_supersedes,
            id=revision_id,
        )

    def supersede(
        self,
        polygon: Sequence[object],
        *,
        run_id: uuid.UUID | None = None,
        provenance_id: uuid.UUID | None = None,
    ) -> FragmentOutlineRevision:
        """Return a new machine revision. This polygon stays as it was.

        The new row stores ``supersedes_id`` pointing at this id. See
        ``FragmentOutlineRevision`` in ``docs/DATA_MODEL.md``. Storing that
        row appends ``invalidated`` on this revision's edges and on joins
        that cite them. Those content rows stay.
        """
        if self.run_id is None or self.provenance_id is None:
            raise ValueError("A machine revision supersedes with its run and envelope.")
        return FragmentOutlineRevision.create(
            fragment_id=self.fragment_id,
            frame_id=self.frame_id,
            polygon=polygon,
            run_id=self.run_id if run_id is None else run_id,
            provenance_id=(
                self.provenance_id if provenance_id is None else provenance_id
            ),
            supersedes_id=self.id,
        )

    def correct(
        self,
        polygon: Sequence[object],
        *,
        operator_id: str,
        session_id: str,
    ) -> FragmentOutlineRevision:
        """Return a human correction. This polygon stays as it was.

        See ``FragmentOutlineRevision`` in ``docs/DATA_MODEL.md`` and
        ``docs/adr/0013-human-outline-correction.md``. The new row is class
        ``interpretation`` with producer ``human``. ``run_id`` is null.
        There is no machine envelope. ``supersedes_id`` cites this revision.
        Storing that row appends ``invalidated`` on this revision's edges
        and on joins that cite them. Those content rows stay.
        """
        return FragmentOutlineRevision.human(
            fragment_id=self.fragment_id,
            frame_id=self.frame_id,
            polygon=polygon,
            operator_id=operator_id,
            session_id=session_id,
            supersedes_id=self.id,
        )

    @classmethod
    def human(
        cls,
        *,
        fragment_id: uuid.UUID,
        frame_id: uuid.UUID,
        polygon: Sequence[object],
        operator_id: str,
        session_id: str,
        supersedes_id: uuid.UUID | None = None,
    ) -> FragmentOutlineRevision:
        """Build a human outline, with or without a machine predecessor.

        See ``docs/adr/0025-operator-outline-and-skip.md``. When
        ``supersedes_id`` is set it cites the machine revision this row
        corrects, as ADR 0013 decides. When it is None there is no machine
        predecessor, for example when segmentation failed. The id omits an
        absent ``supersedes_id``; it is not stored as null in the id.
        """
        stored_fragment = _require_uuid(fragment_id, "fragment_id")
        stored_frame = _require_uuid(frame_id, "frame_id")
        stored_polygon = _polygon(polygon)
        stored_operator = _require_text(operator_id, "operator_id")
        stored_session = _require_text(session_id, "session_id")
        stored_supersedes = (
            None
            if supersedes_id is None
            else _require_uuid(supersedes_id, "supersedes_id")
        )
        id_inputs: list[Any] = [stored_fragment]
        if stored_supersedes is not None:
            id_inputs.append(stored_supersedes)
        id_inputs.extend([stored_operator, stored_session, stored_polygon])
        revision_id = content_id(id_inputs)
        if stored_supersedes is not None and stored_supersedes == revision_id:
            raise ValueError("supersedes_id cites a previous outline revision.")
        return cls(
            fragment_id=stored_fragment,
            frame_id=stored_frame,
            polygon=stored_polygon,
            producer="human",
            run_id=None,
            epistemic_class="interpretation",
            provenance_id=None,
            supersedes_id=stored_supersedes,
            operator_id=stored_operator,
            session_id=stored_session,
            id=revision_id,
        )

    def id_inputs(self) -> list[Any]:
        """Run id and polygon, or the human correction's distinguishing fields.

        A null ``run_id`` uses the fragment, the superseded revision when
        one exists, the operator, the session, and the polygon. An absent
        ``supersedes_id`` is omitted from the id; it is not stored as null.
        Two corrections that share a polygon and differ in any of those
        fields are different rows.
        """
        if self.run_id is None:
            inputs: list[Any] = [self.fragment_id]
            if self.supersedes_id is not None:
                inputs.append(self.supersedes_id)
            inputs.extend([self.operator_id, self.session_id, self.polygon])
            return inputs
        return [self.run_id, self.polygon]

    def __post_init__(self) -> None:
        if self.epistemic_class != "interpretation":
            raise ValueError("An outline revision's epistemic class is interpretation.")
        if self.producer == "machine":
            if self.run_id is None or self.provenance_id is None:
                raise ValueError("A detector outline has a run and an envelope.")
            if self.operator_id is not None or self.session_id is not None:
                raise ValueError("A detector outline has producer machine.")
        elif self.producer == "human":
            if self.run_id is not None or self.provenance_id is not None:
                raise ValueError("A human outline correction has no machine envelope.")
            if not self.operator_id or not self.session_id:
                raise ValueError(
                    "A human outline correction sets operator_id and session_id."
                )
            # supersedes_id is None when there is no machine predecessor,
            # for example when segmentation failed (ADR 0025).
        else:
            raise ValueError("An outline producer is machine or human.")
        if self.supersedes_id == self.id:
            raise ValueError("supersedes_id cites a previous outline revision.")
        if self.id != content_id(self.id_inputs()):
            raise ValueError("FragmentOutlineRevision.id does not match its id inputs.")


class OutlineRevisionLog:
    """Append-only ``FragmentOutlineRevision`` rows.

    ``insert`` appends the first ``StatusEvent`` in the same write. See the
    insert rule for ``FragmentOutlineRevision`` under ``StatusEvent`` in
    ``docs/DATA_MODEL.md``. When the new row supersedes a stored revision,
    that write also appends ``invalidated`` on each ``EdgeArc`` of the
    superseded revision and on each join that cites one of those edges. See
    ``FragmentOutlineRevision`` in ``docs/DATA_MODEL.md``. The content rows
    stay. A later rank omits the invalidated joins. The current status is
    that event stream. It is not a column on the outline.
    """

    def __init__(
        self,
        edges: EdgeArcLog | None = None,
        joins: JoinHypothesisLog | None = None,
    ) -> None:
        self._rows: list[FragmentOutlineRevision] = []
        self._edges = EdgeArcLog() if edges is None else edges
        self._joins = JoinHypothesisLog() if joins is None else joins

    @property
    def rows(self) -> tuple[FragmentOutlineRevision, ...]:
        return tuple(self._rows)

    def by_id(self, revision_id: uuid.UUID) -> FragmentOutlineRevision:
        """Return the stored revision. The polygon is the one that was inserted."""
        for row in self._rows:
            if row.id == revision_id:
                return row
        raise KeyError("No FragmentOutlineRevision has that id.")

    def insert(
        self,
        stream: StatusStream,
        outline: FragmentOutlineRevision,
        *,
        recorded_at: str,
        actor: str,
    ) -> StatusEvent:
        """Store ``outline`` and append ``proposed`` in the same write.

        This write is not a machine rejection, so the event is ``proposed``.
        See the ``FragmentOutlineRevision`` insert rule under ``StatusEvent``
        in ``docs/DATA_MODEL.md``. When ``outline`` supersedes a stored
        revision, the same write appends ``invalidated`` on that revision's
        edges and on joins that cite those edges. The outline object is not
        modified, and neither are the edge or join rows. A later rank omits
        the invalidated joins.
        """
        if not isinstance(outline, FragmentOutlineRevision):
            raise TypeError("insert stores a FragmentOutlineRevision.")
        if any(row.id == outline.id for row in self._rows):
            raise ValueError(
                "An outline revision is inserted once. A later polygon is a new row."
            )
        if outline.supersedes_id is not None and not any(
            row.id == outline.supersedes_id for row in self._rows
        ):
            raise ValueError("supersedes_id cites a stored outline revision.")
        if stream.current_status(outline.id) is not None:
            raise ValueError(
                "An outline revision is inserted once, with its first status event."
            )
        edges, joins = _superseded_dependents(
            stream,
            self._edges,
            self._joins,
            outline.supersedes_id,
        )
        event = stream.append(
            target_id=outline.id,
            status="proposed",
            recorded_at=recorded_at,
            actor=actor,
        )
        for dependent in (*edges, *joins):
            stream.append(
                target_id=dependent,
                status="invalidated",
                recorded_at=recorded_at,
                actor=actor,
            )
        self._rows.append(outline)
        return event


def _superseded_dependents(
    stream: StatusStream,
    edges: EdgeArcLog,
    joins: JoinHypothesisLog,
    supersedes_id: uuid.UUID | None,
) -> tuple[tuple[uuid.UUID, ...], tuple[uuid.UUID, ...]]:
    """Return edge ids and citing join ids for the superseded revision.

    A revision with no edges returns no ids. See ``FragmentOutlineRevision``
    in ``docs/DATA_MODEL.md``. The content rows are not changed. A later
    rank omits joins whose latest status is ``invalidated``.
    """
    if supersedes_id is None:
        return (), ()
    owned = tuple(
        sorted(
            (edge for edge in edges.rows if edge.outline_revision_id == supersedes_id),
            key=lambda edge: edge.id.bytes,
        )
    )
    if not owned:
        return (), ()
    edge_ids = {edge.id for edge in owned}
    citing = tuple(
        sorted(
            (
                join
                for join in joins.rows
                if join.edge_a_id in edge_ids or join.edge_b_id in edge_ids
            ),
            key=lambda join: join.id.bytes,
        )
    )
    for edge in owned:
        if stream.current_status(edge.id) is None:
            raise ValueError("An edge has a status event.")
    for join in citing:
        if stream.current_status(join.id) is None:
            raise ValueError("A join has a status event.")
    return tuple(edge.id for edge in owned), tuple(join.id for join in citing)
