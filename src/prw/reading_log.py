"""Append a reading and list the rows stored for one fragment.

A reading is an interpretation. Accepting one appends a validation
decision and does not rewrite the row. A human correction is a new row.
The earlier reading stays. This module does not import Qt and does not
download a model.
"""

from __future__ import annotations

import math
import unicodedata
import uuid
from collections.abc import Sequence

from prw.provenance import StatusEvent, StatusStream
from prw.rank_project import read_decisions
from prw.readings import (
    GraphemeHypothesis,
    ReadingHypothesis,
    ReadingLog,
    human_reading,
    require_grapheme_status,
)
from prw.readings_view import ReadingRow, reading_row
from prw.review import LOCAL_OPERATOR, ValidationDecision
from prw.store import ProjectStore


def grapheme_inputs(
    text: str,
    text_status: str,
    ink_region: Sequence[object],
) -> tuple[tuple[str, str, Sequence[object]], ...]:
    """One grapheme per code point of ``text`` in Unicode NFC.

    Accents stay. Final sigma stays. ``text_status`` is ``human_read`` or
    ``unclear`` for every grapheme. ``missing`` is refused.
    """
    if not isinstance(text, str) or text == "":
        raise ValueError("A reading cites its graphemes.")
    stored = unicodedata.normalize("NFC", text)
    if stored == "":
        raise ValueError("A reading cites its graphemes.")
    status = require_grapheme_status("human", text_status)
    return tuple((char, status, ink_region) for char in stored)


def parse_ink_region(token: str) -> tuple[tuple[float, float], ...]:
    """Parse ``x,y;x,y;x,y`` into a polygon of at least three vertices."""
    if not isinstance(token, str) or token == "":
        raise ValueError("An ink region has at least three vertices.")
    points: list[tuple[float, float]] = []
    for part in token.split(";"):
        x_text, separator, y_text = part.partition(",")
        if separator != "," or x_text == "" or y_text == "":
            raise ValueError("An ink-region vertex is x,y.")
        try:
            x_coord = float(x_text)
            y_coord = float(y_text)
        except ValueError as exc:
            raise ValueError("An ink-region vertex is x,y.") from exc
        if not math.isfinite(x_coord) or not math.isfinite(y_coord):
            raise ValueError("An ink-region coordinate is a finite number.")
        points.append((x_coord, y_coord))
    if len(points) < 3:
        raise ValueError("An ink region has at least three vertices.")
    return tuple(points)


def commit_human_reading(
    store: ProjectStore,
    *,
    anchor_id: uuid.UUID,
    script: str,
    language: str,
    session_id: str,
    frame_id: uuid.UUID,
    graphemes: Sequence[tuple[str, str, Sequence[object]]],
    supersedes_id: uuid.UUID | None,
    text_line_id: uuid.UUID | None,
    recorded_at: str,
    actor: str,
) -> ReadingHypothesis:
    """Append one human reading and its graphemes. There is no run.

    ``actor`` is ``local-operator``. A second insert of the same id is
    refused. ``supersedes_id`` cites a stored reading and does not rewrite it.
    """
    if actor != LOCAL_OPERATOR:
        raise ValueError("actor is local-operator.")
    if (
        supersedes_id is not None
        and store.fetch("reading_hypothesis", str(supersedes_id)) is None
    ):
        raise ValueError("supersedes_id cites a previous reading.")
    reading, stored = human_reading(
        anchor_id=anchor_id,
        script=script,
        language=language,
        operator_id=LOCAL_OPERATOR,
        session_id=session_id,
        frame_id=frame_id,
        graphemes=graphemes,
        supersedes_id=supersedes_id,
        text_line_id=text_line_id,
    )
    store_reading(store, reading, stored, recorded_at=recorded_at, actor=actor)
    return reading


def store_reading(
    store: ProjectStore,
    reading: ReadingHypothesis,
    graphemes: Sequence[GraphemeHypothesis],
    *,
    recorded_at: str,
    actor: str,
) -> tuple[StatusEvent, ...]:
    """Insert ``reading`` and its graphemes, each with ``proposed``.

    The same id is refused. The row is not rewritten.
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("A reading is written into a ProjectStore.")
    if not isinstance(reading, ReadingHypothesis):
        raise TypeError("store_reading stores a ReadingHypothesis.")
    if actor != LOCAL_OPERATOR:
        raise ValueError("actor is local-operator.")
    if store.fetch("reading_hypothesis", str(reading.id)) is not None:
        raise ValueError("A reading is inserted once, with its first status event.")
    events = ReadingLog().insert(
        StatusStream(),
        reading,
        graphemes,
        recorded_at=recorded_at,
        actor=actor,
    )
    _insert_reading(store, reading)
    for grapheme in graphemes:
        _insert_grapheme(store, grapheme)
    for event in events:
        _insert_status(store, event)
    return events


def load_reading_rows(
    store: ProjectStore, anchor_id: uuid.UUID
) -> tuple[ReadingRow, ...]:
    """Readings for ``anchor_id``, oldest insert first.

    Each row keeps class, producer, text status, and the latest validation
    word. Readings for another fragment are omitted. Nothing is deleted.
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("Readings are loaded from a ProjectStore.")
    if not isinstance(anchor_id, uuid.UUID):
        raise TypeError("anchor_id is a UUID.")
    decisions = read_decisions(store)
    rows = store.connection.execute(
        'SELECT "id" FROM "reading_hypothesis" ORDER BY rowid'
    ).fetchall()
    listed: list[ReadingRow] = []
    for item in rows:
        record = store.fetch("reading_hypothesis", str(item["id"]))
        if record is None:
            raise ValueError("A listed reading row is missing.")
        stored_anchor = uuid.UUID(str(record["anchor_id"]))
        if stored_anchor != anchor_id:
            continue
        texts, statuses = _grapheme_texts(store, record["grapheme_ids"])
        supersedes = record.get("supersedes_id")
        text_line = record.get("text_line_id")
        listed.append(
            reading_row(
                reading_id=uuid.UUID(str(record["id"])),
                anchor_id=stored_anchor,
                text_line_id=None if text_line is None else uuid.UUID(str(text_line)),
                texts=texts,
                producer=str(record["producer"]),
                text_statuses=statuses,
                validation=_latest_decision(decisions, uuid.UUID(str(record["id"]))),
                supersedes_id=None
                if supersedes is None
                else uuid.UUID(str(supersedes)),
            )
        )
    return tuple(listed)


def _grapheme_texts(
    store: ProjectStore, grapheme_ids: object
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if isinstance(grapheme_ids, str) or not isinstance(grapheme_ids, list):
        raise ValueError("grapheme_ids is a JSON array of UUIDs.")
    texts: list[str] = []
    statuses: list[str] = []
    for grapheme_id in grapheme_ids:
        grapheme = store.fetch("grapheme_hypothesis", str(grapheme_id))
        if grapheme is None:
            raise ValueError("A reading cites a stored grapheme.")
        texts.append(str(grapheme["text"]))
        statuses.append(str(grapheme["text_status"]))
    return tuple(texts), tuple(statuses)


def _latest_decision(
    decisions: tuple[ValidationDecision, ...],
    target_id: uuid.UUID,
) -> str | None:
    found: str | None = None
    for decision in decisions:
        if decision.target_hypothesis_id == target_id:
            found = decision.decision
    return found


def _insert_reading(store: ProjectStore, reading: ReadingHypothesis) -> None:
    row: dict[str, object] = {
        "id": reading.id,
        "anchor_id": reading.anchor_id,
        "grapheme_ids": list(reading.grapheme_ids),
        "script": reading.script,
        "language": reading.language,
        "producer": reading.producer,
        "epistemic_class": reading.epistemic_class,
    }
    if reading.run_id is not None:
        row["run_id"] = reading.run_id
    if reading.provenance_id is not None:
        row["provenance_id"] = reading.provenance_id
    if reading.operator_id is not None:
        row["operator_id"] = reading.operator_id
    if reading.session_id is not None:
        row["session_id"] = reading.session_id
    if reading.supersedes_id is not None:
        row["supersedes_id"] = reading.supersedes_id
    if reading.text_line_id is not None:
        row["text_line_id"] = reading.text_line_id
    store.insert("reading_hypothesis", row)


def _insert_grapheme(store: ProjectStore, grapheme: GraphemeHypothesis) -> None:
    row: dict[str, object] = {
        "id": grapheme.id,
        "reading_id": grapheme.reading_id,
        "text": grapheme.text,
        "text_status": grapheme.text_status,
        "epistemic_class": grapheme.epistemic_class,
        "ink_region_frame_id": grapheme.ink_region_frame_id,
        "ink_region": [list(point) for point in grapheme.ink_region],
        "producer": grapheme.producer,
        "position": grapheme.position,
    }
    if grapheme.run_id is not None:
        row["run_id"] = grapheme.run_id
    if grapheme.operator_id is not None:
        row["operator_id"] = grapheme.operator_id
    if grapheme.session_id is not None:
        row["session_id"] = grapheme.session_id
    store.insert("grapheme_hypothesis", row)


def _insert_status(store: ProjectStore, event: StatusEvent) -> None:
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
