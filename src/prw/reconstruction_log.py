"""Append a working reconstruction and its first status event.

A rename is a new row. The earlier row is not rewritten. This module does
not import Qt.
"""

from __future__ import annotations

import uuid

from prw.provenance import HypothesisStatus, StatusEvent, StatusStream
from prw.reconstructions import (
    WorkingReconstruction,
    reconstruction_store_row,
    working_reconstruction_from_row,
)
from prw.schema import StoreError
from prw.store import ProjectStore

_TABLE = "working_reconstruction"


def commit_working_reconstruction(
    store: ProjectStore,
    reconstruction: WorkingReconstruction,
    *,
    actor: str,
) -> StatusEvent:
    """Insert the row and its first ``proposed`` status event.

    The same bytes are a no-op. A second ``created_at`` for the same content
    id is refused, and the stored row is not rewritten. The status event's
    ``recorded_at`` is the row's ``created_at``.
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("A working reconstruction is written into a ProjectStore.")
    if not isinstance(reconstruction, WorkingReconstruction):
        raise TypeError("commit stores a WorkingReconstruction.")
    if not isinstance(actor, str) or actor == "":
        raise ValueError("actor is required.")
    existing = store.fetch(_TABLE, str(reconstruction.id))
    if existing is None:
        store.insert(_TABLE, reconstruction_store_row(reconstruction))
    else:
        loaded = working_reconstruction_from_row(existing)
        if loaded != reconstruction:
            raise StoreError(
                "That working reconstruction is already recorded. "
                "The earlier row stays."
            )
    return _ensure_proposed(store, reconstruction, actor=actor)


def load_working_reconstructions(
    store: ProjectStore,
) -> tuple[WorkingReconstruction, ...]:
    """Read every working reconstruction, oldest insert first."""
    if not isinstance(store, ProjectStore):
        raise TypeError("Working reconstructions are loaded from a ProjectStore.")
    rows = store.connection.execute(
        'SELECT "id" FROM "working_reconstruction" ORDER BY rowid'
    ).fetchall()
    loaded: list[WorkingReconstruction] = []
    for item in rows:
        row_id = item["id"]
        if not isinstance(row_id, str):
            raise ValueError("working_reconstruction.id is a UUID.")
        fetched = store.fetch(_TABLE, row_id)
        if fetched is None:
            raise ValueError("A listed working reconstruction row is missing.")
        loaded.append(working_reconstruction_from_row(fetched))
    return tuple(loaded)


def _ensure_proposed(
    store: ProjectStore,
    reconstruction: WorkingReconstruction,
    *,
    actor: str,
) -> StatusEvent:
    existing = _first_status(store, reconstruction.id)
    if existing is not None:
        return existing
    stream = StatusStream()
    event = stream.append(
        target_id=reconstruction.id,
        status="proposed",
        recorded_at=reconstruction.created_at,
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


def _first_status(store: ProjectStore, target_id: uuid.UUID) -> StatusEvent | None:
    row = store.connection.execute(
        'SELECT "id", "target_id", "status", "recorded_at", "actor" '
        'FROM "status_event" WHERE "target_id" = ? ORDER BY rowid LIMIT 1',
        (str(target_id),),
    ).fetchone()
    if row is None:
        return None
    return _status_from_sql(row)


def _status_from_sql(row: object) -> StatusEvent:
    status = _known_status(_cell(row, "status"))
    recorded_at = _cell(row, "recorded_at")
    actor = _cell(row, "actor")
    if not isinstance(recorded_at, str) or not isinstance(actor, str):
        raise ValueError("A status event has a timestamp and an actor.")
    return StatusEvent(
        id=_uuid_field(_cell(row, "id"), "id"),
        target_id=_uuid_field(_cell(row, "target_id"), "target_id"),
        status=status,
        recorded_at=recorded_at,
        actor=actor,
    )


def _cell(row: object, key: str) -> object:
    try:
        return row[key]  # type: ignore[index]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("A status event row is missing a field.") from exc


def _known_status(value: object) -> HypothesisStatus:
    if value == "proposed":
        return "proposed"
    if value == "rejected":
        return "rejected"
    if value == "rejected-via-ValidationDecision":
        return "rejected-via-ValidationDecision"
    if value == "contested":
        return "contested"
    if value == "invalidated":
        return "invalidated"
    raise ValueError("A status event has a known status.")


def _uuid_field(value: object, label: str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str):
        try:
            return uuid.UUID(value)
        except ValueError as exc:
            raise ValueError(f"{label} is a UUID.") from exc
    raise TypeError(f"{label} is a UUID.")
