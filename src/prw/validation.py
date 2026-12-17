"""Append-only validation decisions for joins, assemblies, and readings.

Accepting an assembly is blocked when a contained join's current status is
``rejected`` or ``rejected-via-ValidationDecision``. Rejecting a join appends
``contested`` on every assembly whose ``join_ids`` contain it. A decision
does not rewrite the hypothesis row, does not change its epistemic class,
and does not change a grapheme's text status. ``human_validated`` stays a
decision. Rank is not assigned here. Every join remains a hypothesis.

The log is in memory. ``load_validation_log`` and ``commit_validation`` use
the schema version 1 tables that already store hypotheses, status events,
and decisions. They add no table.

These helpers are internal. They are not a stable public API.
The in-memory join review log is a separate writer and is not called here.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from prw.identity import canonical_json_bytes
from prw.joins import JoinHypothesis
from prw.provenance import (
    AssemblyContent,
    HypothesisStatus,
    StatusEvent,
    StatusStream,
)
from prw.rank_project import read_decisions
from prw.readings import GraphemeHypothesis, ReadingHypothesis
from prw.review import DecisionWord, ValidationDecision
from prw.store import ProjectStore

HYPOTHESIS_BANNER = "Every join is a hypothesis. Rank 1 is not a mate."
ACCEPT_BLOCKED = (
    "Accepting this assembly is blocked because a contained join is rejected."
)

_REJECTED_JOIN = frozenset({"rejected", "rejected-via-ValidationDecision"})
_TABLES = frozenset(
    {
        "join_hypothesis",
        "assembly_hypothesis",
        "reading_hypothesis",
        "grapheme_hypothesis",
        "status_event",
    }
)
_STATUS = frozenset(
    {
        "proposed",
        "rejected",
        "rejected-via-ValidationDecision",
        "contested",
        "invalidated",
    }
)

type TargetKind = Literal["join", "assembly", "reading", "grapheme"]
type EpistemicClass = Literal["hypothesis", "interpretation"]
type HypothesisRecord = (
    JoinHypothesis | AssemblyContent | ReadingHypothesis | GraphemeHypothesis
)


class AssemblyAcceptanceBlocked(ValueError):
    """An assembly accept was refused. No decision and no status were written."""


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """The decision and status events one ``decide`` call appended."""

    decision: ValidationDecision
    status_events: tuple[StatusEvent, ...]
    target_kind: TargetKind
    epistemic_class: EpistemicClass


@dataclass(frozen=True, slots=True)
class _Target:
    kind: TargetKind
    epistemic_class: EpistemicClass
    join_ids: tuple[uuid.UUID, ...]
    record: HypothesisRecord | None


class ValidationLog:
    """Hypotheses plus an append-only decision log and status stream.

    Join, assembly, reading, and grapheme objects passed to ``create`` stay
    as they were. A log loaded from a project stores their ids and, for an
    assembly, its ``join_ids``.
    """

    def __init__(
        self,
        targets: dict[uuid.UUID, _Target],
        status: StatusStream,
        decisions: list[ValidationDecision],
    ) -> None:
        self._targets = targets
        self._status = status
        self._decisions = decisions

    @classmethod
    def create(
        cls,
        *,
        joins: Sequence[JoinHypothesis] = (),
        assemblies: Sequence[AssemblyContent] = (),
        readings: Sequence[ReadingHypothesis] = (),
        graphemes: Sequence[GraphemeHypothesis] = (),
        status_events: Sequence[StatusEvent] = (),
        decisions: Sequence[ValidationDecision] = (),
    ) -> ValidationLog:
        """Build a log from records already in memory."""
        targets: dict[uuid.UUID, _Target] = {}
        for join in joins:
            if not isinstance(join, JoinHypothesis):
                raise TypeError("joins entries are JoinHypothesis records.")
            _add_target(
                targets,
                join.id,
                _Target("join", "hypothesis", (), join),
            )
        for assembly in assemblies:
            if not isinstance(assembly, AssemblyContent):
                raise TypeError("assemblies entries are AssemblyContent records.")
            _add_target(
                targets,
                assembly.id,
                _Target("assembly", "hypothesis", assembly.join_ids, assembly),
            )
        for reading in readings:
            if not isinstance(reading, ReadingHypothesis):
                raise TypeError("readings entries are ReadingHypothesis records.")
            _add_target(
                targets,
                reading.id,
                _Target("reading", "interpretation", (), reading),
            )
        for grapheme in graphemes:
            if not isinstance(grapheme, GraphemeHypothesis):
                raise TypeError("graphemes entries are GraphemeHypothesis records.")
            _add_target(
                targets,
                grapheme.id,
                _Target("grapheme", "interpretation", (), grapheme),
            )
        status = StatusStream()
        for event in status_events:
            if not isinstance(event, StatusEvent):
                raise TypeError("status_events entries are StatusEvent records.")
            status.replay(event)
        stored: list[ValidationDecision] = []
        for decision in decisions:
            if not isinstance(decision, ValidationDecision):
                raise TypeError("decisions entries are ValidationDecision records.")
            stored.append(decision)
        return cls(targets, status, stored)

    def decide(
        self,
        target_id: uuid.UUID,
        decision: str,
        *,
        actor: str,
        decided_at: str,
        comment: str | None = None,
    ) -> ValidationResult:
        """Append one decision. A blocked assembly accept writes nothing.

        ``reject`` appends ``rejected-via-ValidationDecision`` on the target.
        Rejecting a join also appends ``contested`` on each assembly that
        lists that join. Accept and defer do not append a status event.
        """
        if not isinstance(target_id, uuid.UUID):
            raise TypeError("target_id is a UUID.")
        stored_decision = _decision_word(decision)
        target = self._require(target_id)
        stored_comment = None if comment in (None, "") else comment
        record = ValidationDecision(
            id=uuid.uuid4(),
            target_hypothesis_id=target_id,
            actor=actor,
            decided_at=decided_at,
            decision=stored_decision,
            comment=stored_comment,
        )
        if stored_decision == "accept" and target.kind == "assembly":
            self._require_accept(target)
        self._require_status(target_id, "A hypothesis has a status event.")
        events: list[StatusEvent] = []
        if stored_decision == "reject":
            if target.kind == "join":
                for assembly_id in self._containing(target_id):
                    self._require_status(
                        assembly_id,
                        "An assembly has a status event.",
                    )
            events.append(
                self._status.append(
                    target_id=target_id,
                    status="rejected-via-ValidationDecision",
                    recorded_at=decided_at,
                    actor=actor,
                )
            )
            if target.kind == "join":
                for assembly_id in self._containing(target_id):
                    events.append(
                        self._status.append(
                            target_id=assembly_id,
                            status="contested",
                            recorded_at=decided_at,
                            actor=actor,
                        )
                    )
        self._decisions.append(record)
        return ValidationResult(
            decision=record,
            status_events=tuple(events),
            target_kind=target.kind,
            epistemic_class=target.epistemic_class,
        )

    def decisions(self) -> tuple[ValidationDecision, ...]:
        """Decisions in append order."""
        return tuple(self._decisions)

    def status_events(self) -> tuple[StatusEvent, ...]:
        """Status events in append order."""
        return self._status.events

    def current_status(self, target_id: uuid.UUID) -> HypothesisStatus | None:
        """Latest status for one hypothesis in this log."""
        self._require(target_id)
        return self._status.current_status(target_id)

    def epistemic_class(self, target_id: uuid.UUID) -> EpistemicClass:
        """The class stored on the hypothesis. A decision does not change it."""
        return self._require(target_id).epistemic_class

    def content_bytes(self, target_id: uuid.UUID) -> bytes:
        """Canonical hypothesis bytes for a record this log was given.

        A project-loaded id has no bytes here. The stored row is unchanged
        because a decision inserts a new decision and new status events.
        """
        record = self._require(target_id).record
        if record is None:
            raise ValueError("Hypothesis bytes were not loaded with this log.")
        return _record_bytes(record)

    def _require(self, target_id: uuid.UUID) -> _Target:
        found = self._targets.get(target_id)
        if found is None:
            raise ValueError("No hypothesis has that id.")
        return found

    def _require_status(self, target_id: uuid.UUID, message: str) -> None:
        if self._status.current_status(target_id) is None:
            raise ValueError(message)

    def _require_accept(self, assembly: _Target) -> None:
        for join_id in assembly.join_ids:
            if join_id not in self._targets or self._targets[join_id].kind != "join":
                raise ValueError("A contained join is not in this validation log.")
            status = self._status.current_status(join_id)
            if status is None:
                raise ValueError("A contained join has a status event.")
            if status in _REJECTED_JOIN:
                raise AssemblyAcceptanceBlocked(ACCEPT_BLOCKED)

    def _containing(self, join_id: uuid.UUID) -> tuple[uuid.UUID, ...]:
        found = [
            target_id
            for target_id, target in self._targets.items()
            if target.kind == "assembly" and join_id in target.join_ids
        ]
        found.sort(key=lambda item: item.bytes)
        return tuple(found)


def load_validation_log(store: ProjectStore) -> ValidationLog:
    """Read hypotheses, status events, and decisions from a version 1 project."""
    if not isinstance(store, ProjectStore):
        raise TypeError("A validation log is loaded from a ProjectStore.")
    targets: dict[uuid.UUID, _Target] = {}
    for row_id in _ids(store, "join_hypothesis"):
        _add_target(targets, row_id, _Target("join", "hypothesis", (), None))
    for row_id in _ids(store, "assembly_hypothesis"):
        row = _fetch(store, "assembly_hypothesis", row_id)
        _add_target(
            targets,
            row_id,
            _Target("assembly", "hypothesis", _uuid_list(row.get("join_ids")), None),
        )
    for row_id in _ids(store, "reading_hypothesis"):
        row = _fetch(store, "reading_hypothesis", row_id)
        _add_target(
            targets,
            row_id,
            _Target("reading", _interpretation(row.get("epistemic_class")), (), None),
        )
    for row_id in _ids(store, "grapheme_hypothesis"):
        row = _fetch(store, "grapheme_hypothesis", row_id)
        _add_target(
            targets,
            row_id,
            _Target("grapheme", _interpretation(row.get("epistemic_class")), (), None),
        )
    status = StatusStream()
    for row_id in _ids(store, "status_event"):
        row = _fetch(store, "status_event", row_id)
        status.replay(
            StatusEvent(
                id=row_id,
                target_id=_uuid(row.get("target_id"), "target_id"),
                status=_status(row.get("status")),
                recorded_at=str(row.get("recorded_at")),
                actor=str(row.get("actor")),
            )
        )
    return ValidationLog(targets, status, list(read_decisions(store)))


def validation_log_from_records(records: Sequence[object]) -> ValidationLog:
    """Build a log from assembly-search records.

    Joins, assemblies, and status events are read. Other records are
    ignored. Hypothesis rows are not copied into a new type.
    """
    if isinstance(records, str | bytes) or not isinstance(records, Sequence):
        raise TypeError("Assembly records are a sequence.")
    joins: list[JoinHypothesis] = []
    assemblies: list[AssemblyContent] = []
    events: list[StatusEvent] = []
    for item in records:
        if isinstance(item, JoinHypothesis):
            joins.append(item)
        elif isinstance(item, AssemblyContent):
            assemblies.append(item)
        elif isinstance(item, StatusEvent):
            events.append(item)
    if not assemblies:
        raise ValueError("An assembly decision log needs the assembly hypotheses.")
    return ValidationLog.create(
        joins=tuple(joins),
        assemblies=tuple(assemblies),
        status_events=tuple(events),
    )


def commit_validation(store: ProjectStore, result: ValidationResult) -> None:
    """Insert the new status events and the decision. Hypothesis rows stay put."""
    if not isinstance(store, ProjectStore):
        raise TypeError("A validation decision is written into a ProjectStore.")
    if not isinstance(result, ValidationResult):
        raise TypeError("A committed validation is a ValidationResult.")
    for event in result.status_events:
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
    decision = result.decision
    row: dict[str, object] = {
        "id": decision.id,
        "target_hypothesis_id": decision.target_hypothesis_id,
        "actor": decision.actor,
        "decided_at": decision.decided_at,
        "decision": decision.decision,
    }
    if decision.comment is not None:
        row["comment"] = decision.comment
    store.insert("validation_decision", row)


def _add_target(
    targets: dict[uuid.UUID, _Target],
    target_id: uuid.UUID,
    target: _Target,
) -> None:
    if target_id in targets:
        raise ValueError("A hypothesis id is one record.")
    targets[target_id] = target


def _record_bytes(record: HypothesisRecord) -> bytes:
    if isinstance(record, JoinHypothesis | AssemblyContent):
        return record.content_bytes()
    return canonical_json_bytes(record.content_mapping())


def _ids(store: ProjectStore, table: str) -> tuple[uuid.UUID, ...]:
    if table not in _TABLES:
        raise ValueError("That table is not read by the validation log.")
    rows = store.connection.execute(
        f'SELECT "id" FROM "{table}" ORDER BY rowid'
    ).fetchall()
    return tuple(_uuid(row[0], "id") for row in rows)


def _fetch(store: ProjectStore, table: str, row_id: uuid.UUID) -> dict[str, object]:
    row = store.fetch(table, str(row_id))
    if row is None:
        raise ValueError("A listed hypothesis row is missing.")
    return row


def _uuid_list(value: object) -> tuple[uuid.UUID, ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise ValueError("join_ids is a JSON array of UUIDs.")
    return tuple(_uuid(item, "join_ids") for item in value)


def _uuid(value: object, label: str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        raise ValueError(f"{label} is a UUID.")
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ValueError(f"{label} is a UUID.") from exc


def _status(value: object) -> HypothesisStatus:
    if not isinstance(value, str) or value not in _STATUS:
        raise ValueError(
            "Status is proposed, rejected, rejected-via-ValidationDecision, "
            "contested, or invalidated."
        )
    if value == "proposed":
        return "proposed"
    if value == "rejected":
        return "rejected"
    if value == "rejected-via-ValidationDecision":
        return "rejected-via-ValidationDecision"
    if value == "contested":
        return "contested"
    return "invalidated"


def _decision_word(value: str) -> DecisionWord:
    if value == "accept":
        return "accept"
    if value == "reject":
        return "reject"
    if value == "defer":
        return "defer"
    raise ValueError("A validation decision is accept, reject, or defer.")


def _interpretation(value: object) -> EpistemicClass:
    if value != "interpretation":
        raise ValueError("The epistemic class is interpretation.")
    return "interpretation"
