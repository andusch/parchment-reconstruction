"""Working-reconstruction ids and the label a later interface shows.

A working reconstruction is a hypothesis with ``producer: human``. The id is
a UUIDv5 of the row content. ``created_at`` is not an input. An omitted
``chosen_reading_ids`` or ``supersedes_id`` is absent from that content.
A rename is a new row. This module does not write the store and does not
import Qt.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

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
    return content_id(fields)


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
