"""In-memory reading and grapheme records.

``ReadingHypothesis`` and ``GraphemeHypothesis`` follow
``docs/DATA_MODEL.md``. A reading is epistemic class ``interpretation``.
Producer is ``human``, ``machine``, or ``imported``. A machine grapheme's
text status is ``ocr_inferred``. A human grapheme's text status is
``human_read`` or ``unclear``. ``missing`` is not a grapheme status.
``human_validated`` is a validation decision, not a text status. Supplied
text is not stored here. Stored text is Unicode NFC. This module does not
strip accents and does not map final sigma to sigma.

A machine reading has a run. Its id is a UUIDv5 over that run id and the
reading fields other than ``grapheme_ids``, plus the ordered NFC texts.
A human reading has no run. Its id is a UUIDv5 over that same reading
content, including ``operator_id``, ``session_id``, and the ordered
grapheme text statuses. An absent ``supersedes_id`` or ``text_line_id``
is omitted. Each grapheme id is a
UUIDv5 over the run id when one is set, then the reading id, the
zero-based position, and the grapheme content. The position keeps a
repeated letter a distinct row. It is not a line-order index. The
documented reading id and grapheme id cite each other. These ids do not.
This module does not write a project directory.

Inserting a reading or a grapheme appends one ``StatusEvent`` of
``proposed`` in the same write. The row has no status column. A later
reading is a new row. An accept decision does not rewrite this row.
"""

from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from prw.identity import canonical_json_bytes, content_id
from prw.provenance import StatusEvent, StatusStream

type Point = tuple[float, float]
type GraphemeStatus = Literal["human_read", "unclear", "ocr_inferred"]
type ReadingProducer = Literal["human", "machine", "imported"]

_MACHINE_STATUS = "ocr_inferred"
_HUMAN_STATUSES = frozenset({"human_read", "unclear"})


def _require_uuid(value: object, label: str) -> uuid.UUID:
    if not isinstance(value, uuid.UUID):
        raise TypeError(f"{label} is a UUID.")
    return value


def _require_tag(value: object, label: str) -> str:
    if not isinstance(value, str) or value == "" or value != value.strip():
        raise ValueError(f"{label} is a non-empty tag.")
    return value


def _require_nfc(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("Grapheme text is a string stored in Unicode NFC.")
    if unicodedata.normalize("NFC", value) != value:
        raise ValueError("Grapheme text is stored in Unicode NFC.")
    return value


def _store_nfc(value: object) -> str:
    """Return ``value`` in Unicode NFC. Accents and final sigma stay."""
    if not isinstance(value, str):
        raise TypeError("Grapheme text is a string stored in Unicode NFC.")
    return unicodedata.normalize("NFC", value)


def require_grapheme_status(producer: str, text_status: str) -> GraphemeStatus:
    """Return ``text_status`` when that producer may store it.

    Machine graphemes are ``ocr_inferred``. Human graphemes are
    ``human_read`` or ``unclear``. ``missing``, ``htr_inferred``, and
    ``human_validated`` are refused. An imported reading is not created
    here.
    """
    if not isinstance(producer, str) or not isinstance(text_status, str):
        raise TypeError("A grapheme status is checked for a producer.")
    if text_status == "missing":
        raise ValueError("missing is not a grapheme status.")
    if text_status == "human_validated":
        raise ValueError("human_validated is a validation decision, not a text status.")
    if text_status == "htr_inferred":
        raise ValueError(
            "htr_inferred is not a text status. HTR output stays ocr_inferred."
        )
    if text_status not in {"human_read", "unclear", "ocr_inferred"}:
        raise ValueError(
            "A grapheme text status is human_read, unclear, or ocr_inferred."
        )
    if producer == "machine":
        if text_status != _MACHINE_STATUS:
            raise ValueError("A machine grapheme's text status is ocr_inferred.")
        return "ocr_inferred"
    if producer == "human":
        if text_status not in _HUMAN_STATUSES:
            raise ValueError("A human grapheme's text status is human_read or unclear.")
        if text_status == "human_read":
            return "human_read"
        return "unclear"
    if producer == "imported":
        raise ValueError("An imported reading is not created here.")
    raise ValueError("A reading producer is human, machine, or imported.")


def _require_actor(value: object, label: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{label} is required.")
    return value


def _polygon(vertices: Sequence[object]) -> tuple[Point, ...]:
    if isinstance(vertices, str | bytes):
        raise TypeError("An ink region is a polygon.")
    points: list[Point] = []
    for vertex in vertices:
        if isinstance(vertex, str | bytes) or not isinstance(vertex, Sequence):
            raise TypeError("An ink-region vertex is an x and a y.")
        if len(vertex) != 2:
            raise ValueError("An ink-region vertex is an x and a y.")
        x_coord, y_coord = vertex
        if isinstance(x_coord, bool) or not isinstance(x_coord, int | float):
            raise TypeError("An ink-region coordinate is a finite number.")
        if isinstance(y_coord, bool) or not isinstance(y_coord, int | float):
            raise TypeError("An ink-region coordinate is a finite number.")
        points.append((float(x_coord), float(y_coord)))
    if len(points) < 3:
        raise ValueError("An ink region has at least three vertices.")
    return tuple(points)


def _reading_identity(
    *,
    anchor_id: uuid.UUID,
    provenance_id: uuid.UUID,
    script: str,
    language: str,
    texts: Sequence[str],
) -> dict[str, Any]:
    return {
        "anchor_id": anchor_id,
        "epistemic_class": "interpretation",
        "language": language,
        "producer": "machine",
        "provenance_id": provenance_id,
        "script": script,
        "texts": list(texts),
    }


def _human_reading_content(
    *,
    anchor_id: uuid.UUID,
    script: str,
    language: str,
    texts: Sequence[str],
    text_statuses: Sequence[str],
    operator_id: str,
    session_id: str,
    supersedes_id: uuid.UUID | None,
    text_line_id: uuid.UUID | None,
) -> dict[str, Any]:
    content: dict[str, Any] = {
        "anchor_id": anchor_id,
        "epistemic_class": "interpretation",
        "language": language,
        "operator_id": operator_id,
        "producer": "human",
        "script": script,
        "session_id": session_id,
        "text_statuses": list(text_statuses),
        "texts": list(texts),
    }
    if supersedes_id is not None:
        content["supersedes_id"] = supersedes_id
    if text_line_id is not None:
        content["text_line_id"] = text_line_id
    return content


def _grapheme_content(
    *,
    text: str,
    frame_id: uuid.UUID,
    ink_region: tuple[Point, ...],
    producer: str = "machine",
    text_status: str = "ocr_inferred",
    operator_id: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    content: dict[str, Any] = {
        "epistemic_class": "interpretation",
        "ink_region": ink_region,
        "ink_region_frame_id": frame_id,
        "producer": producer,
        "text": text,
        "text_status": text_status,
    }
    if operator_id is not None:
        content["operator_id"] = operator_id
    if session_id is not None:
        content["session_id"] = session_id
    return content


@dataclass(frozen=True, slots=True)
class GraphemeHypothesis:
    """One grapheme. The row has no status column.

    The epistemic class is ``interpretation``. A machine grapheme has
    producer ``machine``, text status ``ocr_inferred``, and a run. A human
    grapheme has producer ``human``, text status ``human_read`` or
    ``unclear``, no run, and an operator and a session. ``text`` is Unicode
    NFC. ``position`` is the index in the parent reading.
    """

    reading_id: uuid.UUID
    text: str
    text_status: GraphemeStatus
    epistemic_class: Literal["interpretation"]
    ink_region_frame_id: uuid.UUID
    ink_region: tuple[Point, ...]
    producer: ReadingProducer
    run_id: uuid.UUID | None
    position: int
    id: uuid.UUID
    operator_id: str | None = None
    session_id: str | None = None

    @classmethod
    def create(
        cls,
        *,
        reading_id: uuid.UUID,
        text: str,
        frame_id: uuid.UUID,
        ink_region: Sequence[object],
        run_id: uuid.UUID,
        position: int,
    ) -> GraphemeHypothesis:
        """Build one ``ocr_inferred`` grapheme. A different status is rejected."""
        stored_reading = _require_uuid(reading_id, "reading_id")
        stored_run = _require_uuid(run_id, "run_id")
        stored_frame = _require_uuid(frame_id, "ink_region_frame_id")
        stored_text = _require_nfc(text)
        stored_region = _polygon(ink_region)
        if isinstance(position, bool) or not isinstance(position, int) or position < 0:
            raise ValueError("A grapheme position is a zero-based index.")
        require_grapheme_status("machine", "ocr_inferred")
        grapheme_id = content_id(
            [
                stored_run,
                stored_reading,
                position,
                _grapheme_content(
                    text=stored_text,
                    frame_id=stored_frame,
                    ink_region=stored_region,
                ),
            ]
        )
        return cls(
            reading_id=stored_reading,
            text=stored_text,
            text_status="ocr_inferred",
            epistemic_class="interpretation",
            ink_region_frame_id=stored_frame,
            ink_region=stored_region,
            producer="machine",
            run_id=stored_run,
            position=position,
            id=grapheme_id,
        )

    @classmethod
    def create_human(
        cls,
        *,
        reading_id: uuid.UUID,
        text: str,
        text_status: str,
        frame_id: uuid.UUID,
        ink_region: Sequence[object],
        position: int,
        operator_id: str,
        session_id: str,
    ) -> GraphemeHypothesis:
        """Build one human grapheme. There is no run and no machine envelope."""
        stored_status = require_grapheme_status("human", text_status)
        stored_reading = _require_uuid(reading_id, "reading_id")
        stored_frame = _require_uuid(frame_id, "ink_region_frame_id")
        stored_text = _store_nfc(text)
        stored_region = _polygon(ink_region)
        stored_operator = _require_actor(operator_id, "operator_id")
        stored_session = _require_actor(session_id, "session_id")
        if isinstance(position, bool) or not isinstance(position, int) or position < 0:
            raise ValueError("A grapheme position is a zero-based index.")
        content = _grapheme_content(
            text=stored_text,
            frame_id=stored_frame,
            ink_region=stored_region,
            producer="human",
            text_status=stored_status,
            operator_id=stored_operator,
            session_id=stored_session,
        )
        grapheme_id = content_id([stored_reading, position, content])
        return cls(
            reading_id=stored_reading,
            text=stored_text,
            text_status=stored_status,
            epistemic_class="interpretation",
            ink_region_frame_id=stored_frame,
            ink_region=stored_region,
            producer="human",
            run_id=None,
            position=position,
            id=grapheme_id,
            operator_id=stored_operator,
            session_id=stored_session,
        )

    def content_mapping(self) -> dict[str, Any]:
        """Grapheme content. The id inputs are separate from this mapping."""
        return _grapheme_content(
            text=self.text,
            frame_id=self.ink_region_frame_id,
            ink_region=self.ink_region,
            producer=self.producer,
            text_status=self.text_status,
            operator_id=self.operator_id,
            session_id=self.session_id,
        )

    def id_inputs(self) -> list[Any]:
        """Run id when set, then the reading id, position, and content."""
        content = self.content_mapping()
        if self.run_id is None:
            return [self.reading_id, self.position, content]
        return [self.run_id, self.reading_id, self.position, content]

    def content_bytes(self) -> bytes:
        """Canonical bytes of the grapheme id inputs."""
        return canonical_json_bytes(self.id_inputs())

    def __post_init__(self) -> None:
        require_grapheme_status(self.producer, self.text_status)
        if self.epistemic_class != "interpretation":
            raise ValueError("A grapheme's epistemic class is interpretation.")
        if self.producer == "machine":
            if self.run_id is None:
                raise ValueError("A machine grapheme has a run.")
            if self.operator_id is not None or self.session_id is not None:
                raise ValueError("A machine grapheme has producer machine.")
        elif self.producer == "human":
            if self.run_id is not None:
                raise ValueError("A human grapheme has no run.")
            if not self.operator_id or not self.session_id:
                raise ValueError("A human grapheme sets operator_id and session_id.")
        else:
            raise ValueError("An imported reading is not created here.")
        expected = content_id(self.id_inputs())
        if self.id != expected:
            raise ValueError("GraphemeHypothesis.id does not match its content.")


@dataclass(frozen=True, slots=True)
class ReadingHypothesis:
    """One reading. The row has no status column.

    The epistemic class is ``interpretation``. A machine reading has a run
    and an envelope. A human reading has no run, and it sets ``operator_id``
    and ``session_id``. Scores are absent: this record does not store an
    ``htr`` or ``language`` channel. Acceptance does not change this row.
    """

    run_id: uuid.UUID | None
    anchor_id: uuid.UUID
    grapheme_ids: tuple[uuid.UUID, ...]
    texts: tuple[str, ...]
    script: str
    language: str
    producer: ReadingProducer
    epistemic_class: Literal["interpretation"]
    provenance_id: uuid.UUID | None
    id: uuid.UUID
    operator_id: str | None = None
    session_id: str | None = None
    supersedes_id: uuid.UUID | None = None
    text_line_id: uuid.UUID | None = None
    text_statuses: tuple[GraphemeStatus, ...] | None = None

    @classmethod
    def create(
        cls,
        *,
        run_id: uuid.UUID,
        anchor_id: uuid.UUID,
        texts: Sequence[str],
        grapheme_ids: Sequence[uuid.UUID],
        script: str,
        language: str,
        provenance_id: uuid.UUID,
        text_line_id: uuid.UUID | None = None,
    ) -> ReadingHypothesis:
        """Build one machine reading. Scores are not stored.

        ``text_line_id`` cites the line this reading reads. Absent, it is
        omitted from the content id, so a reading that names no line keeps
        the id it had before the field existed.
        """
        stored_run = _require_uuid(run_id, "run_id")
        stored_anchor = _require_uuid(anchor_id, "anchor_id")
        stored_provenance = _require_uuid(provenance_id, "provenance_id")
        stored_script = _require_tag(script, "script")
        stored_language = _require_tag(language, "language")
        stored_texts = tuple(_require_nfc(item) for item in texts)
        stored_ids = tuple(_require_uuid(item, "grapheme_ids") for item in grapheme_ids)
        stored_line = (
            None
            if text_line_id is None
            else _require_uuid(text_line_id, "text_line_id")
        )
        if len(stored_texts) != len(stored_ids):
            raise ValueError("A reading cites one grapheme id per text.")
        if not stored_texts:
            raise ValueError("A reading cites its graphemes.")
        identity = _reading_identity(
            anchor_id=stored_anchor,
            provenance_id=stored_provenance,
            script=stored_script,
            language=stored_language,
            texts=stored_texts,
        )
        if stored_line is not None:
            identity["text_line_id"] = stored_line
        reading_id = content_id([stored_run, identity])
        return cls(
            run_id=stored_run,
            anchor_id=stored_anchor,
            grapheme_ids=stored_ids,
            texts=stored_texts,
            script=stored_script,
            language=stored_language,
            producer="machine",
            epistemic_class="interpretation",
            provenance_id=stored_provenance,
            id=reading_id,
            text_line_id=stored_line,
        )

    @classmethod
    def create_human(
        cls,
        *,
        anchor_id: uuid.UUID,
        texts: Sequence[str],
        text_statuses: Sequence[str],
        grapheme_ids: Sequence[uuid.UUID],
        script: str,
        language: str,
        operator_id: str,
        session_id: str,
        supersedes_id: uuid.UUID | None = None,
        text_line_id: uuid.UUID | None = None,
    ) -> ReadingHypothesis:
        """Build one human reading. There is no run and no score."""
        stored_anchor = _require_uuid(anchor_id, "anchor_id")
        stored_script = _require_tag(script, "script")
        stored_language = _require_tag(language, "language")
        stored_texts = tuple(_store_nfc(item) for item in texts)
        stored_statuses = tuple(
            require_grapheme_status("human", item) for item in text_statuses
        )
        stored_ids = tuple(_require_uuid(item, "grapheme_ids") for item in grapheme_ids)
        stored_operator = _require_actor(operator_id, "operator_id")
        stored_session = _require_actor(session_id, "session_id")
        stored_supersedes = (
            None
            if supersedes_id is None
            else _require_uuid(supersedes_id, "supersedes_id")
        )
        stored_line = (
            None
            if text_line_id is None
            else _require_uuid(text_line_id, "text_line_id")
        )
        if len(stored_texts) != len(stored_ids) or len(stored_texts) != len(
            stored_statuses
        ):
            raise ValueError("A reading cites one grapheme id per text.")
        if not stored_texts:
            raise ValueError("A reading cites its graphemes.")
        content = _human_reading_content(
            anchor_id=stored_anchor,
            script=stored_script,
            language=stored_language,
            texts=stored_texts,
            text_statuses=stored_statuses,
            operator_id=stored_operator,
            session_id=stored_session,
            supersedes_id=stored_supersedes,
            text_line_id=stored_line,
        )
        reading_id = content_id(content)
        if stored_supersedes == reading_id:
            raise ValueError("supersedes_id cites a previous reading.")
        return cls(
            run_id=None,
            anchor_id=stored_anchor,
            grapheme_ids=stored_ids,
            texts=stored_texts,
            script=stored_script,
            language=stored_language,
            producer="human",
            epistemic_class="interpretation",
            provenance_id=None,
            id=reading_id,
            operator_id=stored_operator,
            session_id=stored_session,
            supersedes_id=stored_supersedes,
            text_line_id=stored_line,
            text_statuses=stored_statuses,
        )

    @property
    def text(self) -> str:
        """Ordered grapheme texts, already stored in Unicode NFC."""
        return "".join(self.texts)

    def content_mapping(self) -> dict[str, Any]:
        """Reading identity. Grapheme ids are stored and are not an id input."""
        if self.producer == "human":
            if not self.operator_id or not self.session_id:
                raise ValueError("A human reading sets operator_id and session_id.")
            if self.text_statuses is None:
                raise ValueError("A human reading records each grapheme text status.")
            return _human_reading_content(
                anchor_id=self.anchor_id,
                script=self.script,
                language=self.language,
                texts=self.texts,
                text_statuses=self.text_statuses,
                operator_id=self.operator_id,
                session_id=self.session_id,
                supersedes_id=self.supersedes_id,
                text_line_id=self.text_line_id,
            )
        if self.provenance_id is None:
            raise ValueError("A machine reading has a run and an envelope.")
        mapping = _reading_identity(
            anchor_id=self.anchor_id,
            provenance_id=self.provenance_id,
            script=self.script,
            language=self.language,
            texts=self.texts,
        )
        if self.text_line_id is not None:
            mapping["text_line_id"] = self.text_line_id
        return mapping

    def id_inputs(self) -> dict[str, Any] | list[Any]:
        """Run id and content when a run exists. Otherwise the content alone."""
        content = self.content_mapping()
        if self.run_id is None:
            return content
        return [self.run_id, content]

    def content_bytes(self) -> bytes:
        """Canonical bytes of the reading id inputs."""
        return canonical_json_bytes(self.id_inputs())

    def __post_init__(self) -> None:
        if self.epistemic_class != "interpretation":
            raise ValueError("A reading's epistemic class is interpretation.")
        if self.producer == "machine":
            if self.run_id is None or self.provenance_id is None:
                raise ValueError("A machine reading has a run and an envelope.")
            if self.operator_id is not None or self.session_id is not None:
                raise ValueError("A machine reading has producer machine.")
            if self.supersedes_id is not None:
                raise ValueError("A reading revision has producer human and no run.")
        elif self.producer == "human":
            if self.run_id is not None or self.provenance_id is not None:
                raise ValueError("A human reading has no run.")
            if not self.operator_id or not self.session_id:
                raise ValueError("A human reading sets operator_id and session_id.")
            if self.text_statuses is None or len(self.text_statuses) != len(self.texts):
                raise ValueError("A human reading records each grapheme text status.")
        elif self.producer != "imported":
            raise ValueError("A reading producer is human, machine, or imported.")
        else:
            raise ValueError("An imported reading is not created here.")
        if self.producer == "machine" and self.text_statuses is not None:
            raise ValueError("A machine reading keeps text status on its graphemes.")
        if len(self.texts) != len(self.grapheme_ids) or not self.texts:
            raise ValueError("A reading cites one grapheme id per text.")
        if self.supersedes_id == self.id:
            raise ValueError("supersedes_id cites a previous reading.")
        expected = content_id(self.id_inputs())
        if self.id != expected:
            raise ValueError("ReadingHypothesis.id does not match its content.")


def human_reading(
    *,
    anchor_id: uuid.UUID,
    script: str,
    language: str,
    operator_id: str,
    session_id: str,
    frame_id: uuid.UUID,
    graphemes: Sequence[tuple[str, str, Sequence[object]]],
    supersedes_id: uuid.UUID | None = None,
    text_line_id: uuid.UUID | None = None,
) -> tuple[ReadingHypothesis, tuple[GraphemeHypothesis, ...]]:
    """Build one human reading and its graphemes.

    ``graphemes`` is ``(text, text_status, ink_region)`` in order. Text is
    stored in Unicode NFC. The reading id does not depend on grapheme ids.
    ``supersedes_id`` cites an earlier reading and does not rewrite it.
    """
    if isinstance(graphemes, str | bytes) or not isinstance(graphemes, Sequence):
        raise TypeError("graphemes is a sequence of human graphemes.")
    parsed: list[tuple[str, str, Sequence[object]]] = []
    for item in graphemes:
        if isinstance(item, str | bytes) or not isinstance(item, Sequence):
            raise TypeError("A human grapheme is text, text status, and an ink region.")
        if len(item) != 3:
            raise TypeError("A human grapheme is text, text status, and an ink region.")
        text, status, region = item
        if not isinstance(text, str) or not isinstance(status, str):
            raise TypeError("A human grapheme is text, text status, and an ink region.")
        if isinstance(region, str | bytes) or not isinstance(region, Sequence):
            raise TypeError("An ink region is a polygon.")
        parsed.append((text, status, region))
    if not parsed:
        raise ValueError("A reading cites its graphemes.")
    texts = tuple(_store_nfc(text) for text, _status, _region in parsed)
    statuses = tuple(status for _text, status, _region in parsed)
    draft = ReadingHypothesis.create_human(
        anchor_id=anchor_id,
        texts=texts,
        text_statuses=statuses,
        grapheme_ids=tuple(uuid.UUID(int=index + 1) for index in range(len(texts))),
        script=script,
        language=language,
        operator_id=operator_id,
        session_id=session_id,
        supersedes_id=supersedes_id,
        text_line_id=text_line_id,
    )
    stored = tuple(
        GraphemeHypothesis.create_human(
            reading_id=draft.id,
            text=text,
            text_status=status,
            frame_id=frame_id,
            ink_region=region,
            position=index,
            operator_id=operator_id,
            session_id=session_id,
        )
        for index, (text, status, region) in enumerate(parsed)
    )
    reading = ReadingHypothesis.create_human(
        anchor_id=anchor_id,
        texts=texts,
        text_statuses=tuple(item.text_status for item in stored),
        grapheme_ids=tuple(item.id for item in stored),
        script=script,
        language=language,
        operator_id=operator_id,
        session_id=session_id,
        supersedes_id=supersedes_id,
        text_line_id=text_line_id,
    )
    if reading.id != draft.id:
        raise ValueError("ReadingHypothesis.id does not match its content.")
    return reading, stored


class _HasId(Protocol):
    @property
    def id(self) -> uuid.UUID: ...


class _RowLog[RowT: _HasId]:
    """Append-only rows with one ``proposed`` event in the same write."""

    def __init__(self, record_name: str) -> None:
        self._record_name = record_name
        self._rows: list[RowT] = []

    @property
    def rows(self) -> tuple[RowT, ...]:
        return tuple(self._rows)

    def insert(
        self,
        stream: StatusStream,
        row: RowT,
        *,
        row_id: uuid.UUID,
        recorded_at: str,
        actor: str,
    ) -> StatusEvent:
        """Store ``row`` and append ``proposed`` in the same write."""
        if any(stored.id == row_id for stored in self._rows):
            raise ValueError(
                f"A {self._record_name} is inserted once, with its first status event."
            )
        if stream.current_status(row_id) is not None:
            raise ValueError(
                f"A {self._record_name} is inserted once, with its first status event."
            )
        event = stream.append(
            target_id=row_id,
            status="proposed",
            recorded_at=recorded_at,
            actor=actor,
        )
        self._rows.append(row)
        return event


class ReadingLog:
    """Append-only readings and the graphemes those readings cite."""

    def __init__(self) -> None:
        self._readings: _RowLog[ReadingHypothesis] = _RowLog("reading")
        self._graphemes: _RowLog[GraphemeHypothesis] = _RowLog("grapheme")

    @property
    def readings(self) -> tuple[ReadingHypothesis, ...]:
        return self._readings.rows

    @property
    def graphemes(self) -> tuple[GraphemeHypothesis, ...]:
        return self._graphemes.rows

    def insert(
        self,
        stream: StatusStream,
        reading: ReadingHypothesis,
        graphemes: Sequence[GraphemeHypothesis],
        *,
        recorded_at: str,
        actor: str,
    ) -> tuple[StatusEvent, ...]:
        """Insert the reading and each grapheme, each with ``proposed``."""
        if not isinstance(reading, ReadingHypothesis):
            raise TypeError("insert stores a ReadingHypothesis.")
        stored = tuple(graphemes)
        if tuple(item.id for item in stored) != reading.grapheme_ids:
            raise ValueError("A reading cites the graphemes inserted with it.")
        for index, item in enumerate(stored):
            if not isinstance(item, GraphemeHypothesis):
                raise TypeError("insert stores a GraphemeHypothesis.")
            if item.reading_id != reading.id or item.run_id != reading.run_id:
                raise ValueError("A grapheme cites its parent reading and run.")
            if item.producer != reading.producer:
                raise ValueError("A grapheme has the same producer as its reading.")
            if (
                item.operator_id != reading.operator_id
                or item.session_id != reading.session_id
            ):
                raise ValueError(
                    "A grapheme cites the operator and session of its reading."
                )
            if item.text != reading.texts[index]:
                raise ValueError("A reading cites the grapheme text stored with it.")
            if (
                reading.text_statuses is not None
                and item.text_status != reading.text_statuses[index]
            ):
                raise ValueError(
                    "A reading cites the grapheme text status stored with it."
                )
        events = [
            self._readings.insert(
                stream,
                reading,
                row_id=reading.id,
                recorded_at=recorded_at,
                actor=actor,
            )
        ]
        events.extend(
            self._graphemes.insert(
                stream,
                item,
                row_id=item.id,
                recorded_at=recorded_at,
                actor=actor,
            )
            for item in stored
        )
        return tuple(events)
