"""Qt-free rows for a reading list.

A reading is an interpretation. Producer is ``human``, ``machine``, or
``imported``. Text status stays on the row beside any validation word.
Accepting a reading does not replace that status. Readings are unranked:
no ``htr`` score is stored. This module does not write a project and does
not import Qt.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

READING_NOTE = (
    "Machine reading, interpretation, not validated. "
    "No accuracy claim on real manuscripts."
)
UNRANKED = "unranked: no `htr` score"

type ReadingProducer = Literal["human", "machine", "imported"]
type GraphemeStatus = Literal["human_read", "unclear", "ocr_inferred"]
type ValidationWord = Literal["accept", "reject", "defer"]

_PRODUCERS = frozenset({"human", "machine", "imported"})
_STATUSES = frozenset({"human_read", "unclear", "ocr_inferred"})
_DECISIONS = frozenset({"accept", "reject", "defer"})


@dataclass(frozen=True, slots=True)
class ReadingRow:
    """One reading as a list row. Rank is not stored."""

    reading_id: uuid.UUID
    anchor_id: uuid.UUID
    text_line_id: uuid.UUID | None
    text: str
    epistemic_class: Literal["interpretation"]
    producer: ReadingProducer
    text_statuses: tuple[GraphemeStatus, ...]
    validation: ValidationWord | None
    supersedes_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if self.epistemic_class != "interpretation":
            raise ValueError("A reading row's epistemic class is interpretation.")
        if self.producer not in _PRODUCERS:
            raise ValueError("A reading producer is human, machine, or imported.")
        if not self.text_statuses:
            raise ValueError("A reading row names its grapheme text statuses.")
        for status in self.text_statuses:
            if status not in _STATUSES:
                raise ValueError(
                    "A grapheme text status is human_read, unclear, or ocr_inferred."
                )
        if self.validation is not None and self.validation not in _DECISIONS:
            raise ValueError("A validation decision is accept, reject, or defer.")
        if not isinstance(self.text, str):
            raise TypeError("Reading text is a string.")

    def line(self) -> str:
        """One list line. Class, producer, and text status all stay visible."""
        statuses = " ".join(self.text_statuses)
        line_id = "none" if self.text_line_id is None else str(self.text_line_id)
        shown = (
            f"anchor {self.anchor_id}  "
            f"line {line_id}  "
            f"text {self.text}  "
            f"class {self.epistemic_class}  "
            f"producer {self.producer}  "
            f"text status {statuses}"
        )
        if self.validation is None:
            return shown
        return f"{shown}  validation {self.validation}"


def readings_heading() -> str:
    """The list heading. Readings stay unranked, with no accuracy claim."""
    return f"{READING_NOTE}  {UNRANKED}"


def reading_row(
    *,
    reading_id: uuid.UUID,
    anchor_id: uuid.UUID,
    text_line_id: uuid.UUID | None,
    texts: Sequence[str],
    producer: str,
    text_statuses: Sequence[str],
    validation: str | None,
    supersedes_id: uuid.UUID | None = None,
) -> ReadingRow:
    """Build one row. ``texts`` are joined in order and are not rewritten."""
    if producer not in _PRODUCERS:
        raise ValueError("A reading producer is human, machine, or imported.")
    statuses = tuple(text_statuses)
    if isinstance(texts, str | bytes) or not isinstance(texts, Sequence):
        raise TypeError("texts is a sequence of grapheme texts.")
    stored_producer: ReadingProducer
    if producer == "human":
        stored_producer = "human"
    elif producer == "machine":
        stored_producer = "machine"
    else:
        stored_producer = "imported"
    stored_statuses: list[GraphemeStatus] = []
    for status in statuses:
        if status == "human_read":
            stored_statuses.append("human_read")
        elif status == "unclear":
            stored_statuses.append("unclear")
        elif status == "ocr_inferred":
            stored_statuses.append("ocr_inferred")
        else:
            raise ValueError(
                "A grapheme text status is human_read, unclear, or ocr_inferred."
            )
    stored_validation: ValidationWord | None
    if validation is None:
        stored_validation = None
    elif validation == "accept":
        stored_validation = "accept"
    elif validation == "reject":
        stored_validation = "reject"
    elif validation == "defer":
        stored_validation = "defer"
    else:
        raise ValueError("A validation decision is accept, reject, or defer.")
    return ReadingRow(
        reading_id=reading_id,
        anchor_id=anchor_id,
        text_line_id=text_line_id,
        text="".join(texts),
        epistemic_class="interpretation",
        producer=stored_producer,
        text_statuses=tuple(stored_statuses),
        validation=stored_validation,
        supersedes_id=supersedes_id,
    )
