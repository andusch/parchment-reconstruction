"""Working reconstructions: a named hypothesis that cites one assembly.

The id is a UUIDv5 of the row content. ``created_at`` is not an input. An
omitted ``chosen_reading_ids`` or ``supersedes_id`` is absent from that
content. A rename is a new row. The earlier row stays. This module does not
import Qt.

The label any interface shows is ``Working reconstruction (hypothesis): NAME``.
Every join is a hypothesis. Rank 1 is not a mate.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from prw.identity import content_id

WORKING_RECONSTRUCTION_LABEL = "Working reconstruction (hypothesis): "


def working_reconstruction_label(name: str) -> str:
    """Return the label for ``name``.

    The text is ``Working reconstruction (hypothesis): NAME``.
    """
    checked = _require_name(name)
    return f"{WORKING_RECONSTRUCTION_LABEL}{checked}"


def working_reconstruction_id(
    *,
    name: str,
    assembly_id: uuid.UUID,
    chosen_reading_ids: tuple[uuid.UUID, ...] | None,
    operator_id: str,
    session_id: str,
    supersedes_id: uuid.UUID | None,
    created_at: str,
) -> uuid.UUID:
    """Return the content id. ``created_at`` is checked and is not hashed."""
    _require_timestamp(created_at)
    return content_id(
        _hashed_fields(
            name=name,
            assembly_id=assembly_id,
            chosen_reading_ids=chosen_reading_ids,
            operator_id=operator_id,
            session_id=session_id,
            supersedes_id=supersedes_id,
        )
    )


@dataclass(frozen=True, slots=True)
class WorkingReconstruction:
    """One named hypothesis. There is no status column and no run.

    The producer is ``human``. The epistemic class is ``hypothesis``.
    ``chosen_reading_ids`` is omitted when it is ``None`` and stored when
    it is a tuple, including an empty tuple.
    """

    name: str
    assembly_id: uuid.UUID
    chosen_reading_ids: tuple[uuid.UUID, ...] | None
    operator_id: str
    session_id: str
    supersedes_id: uuid.UUID | None
    created_at: str
    id: uuid.UUID
    producer: Literal["human"] = "human"
    epistemic_class: Literal["hypothesis"] = "hypothesis"

    @classmethod
    def create(
        cls,
        *,
        name: str,
        assembly_id: uuid.UUID,
        chosen_reading_ids: tuple[uuid.UUID, ...] | None,
        operator_id: str,
        session_id: str,
        supersedes_id: uuid.UUID | None,
        created_at: str,
    ) -> WorkingReconstruction:
        """Build one row and the content id that names it."""
        row_id = working_reconstruction_id(
            name=name,
            assembly_id=assembly_id,
            chosen_reading_ids=chosen_reading_ids,
            operator_id=operator_id,
            session_id=session_id,
            supersedes_id=supersedes_id,
            created_at=created_at,
        )
        return cls(
            name=_require_name(name),
            assembly_id=_require_uuid(assembly_id, "assembly_id"),
            chosen_reading_ids=(
                None
                if chosen_reading_ids is None
                else tuple(
                    _require_uuid(item, "chosen_reading_ids")
                    for item in chosen_reading_ids
                )
            ),
            operator_id=_require_text(operator_id, "operator_id"),
            session_id=_require_text(session_id, "session_id"),
            supersedes_id=(
                None
                if supersedes_id is None
                else _require_uuid(supersedes_id, "supersedes_id")
            ),
            created_at=_require_timestamp(created_at),
            id=row_id,
        )

    def __post_init__(self) -> None:
        if self.producer != "human":
            raise ValueError("A working reconstruction has producer human.")
        if self.epistemic_class != "hypothesis":
            raise ValueError(
                "A working reconstruction's epistemic class is hypothesis."
            )
        expected = working_reconstruction_id(
            name=self.name,
            assembly_id=self.assembly_id,
            chosen_reading_ids=self.chosen_reading_ids,
            operator_id=self.operator_id,
            session_id=self.session_id,
            supersedes_id=self.supersedes_id,
            created_at=self.created_at,
        )
        if self.id != expected:
            raise ValueError("WorkingReconstruction.id does not match its content.")

    def id_inputs(self) -> dict[str, object]:
        """The content the id hashes. ``created_at`` is not included."""
        return _hashed_fields(
            name=self.name,
            assembly_id=self.assembly_id,
            chosen_reading_ids=self.chosen_reading_ids,
            operator_id=self.operator_id,
            session_id=self.session_id,
            supersedes_id=self.supersedes_id,
        )


def renamed_working_reconstruction(
    earlier: WorkingReconstruction,
    *,
    name: str,
    created_at: str,
    operator_id: str,
    session_id: str,
) -> WorkingReconstruction:
    """A new row with a new name. The cited assembly and readings stay.

    ``supersedes_id`` is ``earlier.id``. ``earlier`` is not modified.
    """
    if not isinstance(earlier, WorkingReconstruction):
        raise TypeError("A rename cites a working reconstruction.")
    checked = _require_name(name)
    if checked == earlier.name:
        raise ValueError("A rename is a new name.")
    return WorkingReconstruction.create(
        name=checked,
        assembly_id=earlier.assembly_id,
        chosen_reading_ids=earlier.chosen_reading_ids,
        operator_id=operator_id,
        session_id=session_id,
        supersedes_id=earlier.id,
        created_at=created_at,
    )


def reconstruction_store_row(row: WorkingReconstruction) -> dict[str, object]:
    """One ``working_reconstruction`` row. Absent optional fields stay absent."""
    if not isinstance(row, WorkingReconstruction):
        raise TypeError("A working reconstruction row is a WorkingReconstruction.")
    stored: dict[str, object] = {
        "id": row.id,
        "name": row.name,
        "assembly_id": row.assembly_id,
        "producer": row.producer,
        "operator_id": row.operator_id,
        "session_id": row.session_id,
        "epistemic_class": row.epistemic_class,
        "created_at": row.created_at,
    }
    if row.chosen_reading_ids is not None:
        stored["chosen_reading_ids"] = list(row.chosen_reading_ids)
    if row.supersedes_id is not None:
        stored["supersedes_id"] = row.supersedes_id
    return stored


def working_reconstruction_from_row(row: Mapping[str, object]) -> WorkingReconstruction:
    """Build a row from a store fetch. The content id is checked."""
    chosen = row.get("chosen_reading_ids")
    readings: tuple[uuid.UUID, ...] | None
    if chosen is None and "chosen_reading_ids" not in row:
        readings = None
    else:
        readings = _reading_ids(chosen)
    supersedes = row.get("supersedes_id")
    return WorkingReconstruction.create(
        name=_require_text_field(row.get("name"), "name"),
        assembly_id=_uuid_field(row.get("assembly_id"), "assembly_id"),
        chosen_reading_ids=readings,
        operator_id=_require_text_field(row.get("operator_id"), "operator_id"),
        session_id=_require_text_field(row.get("session_id"), "session_id"),
        supersedes_id=(
            None if supersedes is None else _uuid_field(supersedes, "supersedes_id")
        ),
        created_at=_require_text_field(row.get("created_at"), "created_at"),
    )


def _hashed_fields(
    *,
    name: str,
    assembly_id: uuid.UUID,
    chosen_reading_ids: tuple[uuid.UUID, ...] | None,
    operator_id: str,
    session_id: str,
    supersedes_id: uuid.UUID | None,
) -> dict[str, object]:
    _require_text(operator_id, "operator_id")
    _require_text(session_id, "session_id")
    fields: dict[str, object] = {
        "name": _require_name(name),
        "assembly_id": _require_uuid(assembly_id, "assembly_id"),
        "producer": "human",
        "operator_id": operator_id,
        "session_id": session_id,
        "epistemic_class": "hypothesis",
    }
    if chosen_reading_ids is not None:
        fields["chosen_reading_ids"] = [
            _require_uuid(item, "chosen_reading_ids") for item in chosen_reading_ids
        ]
    if supersedes_id is not None:
        fields["supersedes_id"] = _require_uuid(supersedes_id, "supersedes_id")
    return fields


def _reading_ids(value: object) -> tuple[uuid.UUID, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise ValueError("chosen_reading_ids is a list of UUIDs.")
    return tuple(_uuid_field(item, "chosen_reading_ids") for item in value)


def _uuid_field(value: object, label: str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str):
        try:
            return uuid.UUID(value)
        except ValueError as exc:
            raise ValueError(f"{label} is a UUID.") from exc
    raise TypeError(f"{label} is a UUID.")


def _require_text_field(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} is text.")
    return value


def _require_name(value: str) -> str:
    if not isinstance(value, str) or value == "" or value != value.strip():
        raise ValueError("A working reconstruction name is one line of text.")
    if "\n" in value or "\r" in value:
        raise ValueError("A working reconstruction name is one line of text.")
    return value


def _require_text(value: str, label: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{label} is required.")
    return value


def _require_uuid(value: uuid.UUID, label: str) -> uuid.UUID:
    if not isinstance(value, uuid.UUID):
        raise TypeError(f"{label} is a UUID.")
    return value


def _require_timestamp(value: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError("created_at is UTC ISO-8601.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("created_at is UTC ISO-8601.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("created_at is UTC ISO-8601.")
    return value
