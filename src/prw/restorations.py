"""Scholarly restorations: supplied text in epistemic class hypothesis.

``ScholarlyRestoration`` follows ``docs/DATA_MODEL.md``. Supplied content
lives only here, stored in Unicode NFC. The editorial convention is
``leiden``. The marker text is filled at export time. Producer is
``human`` or ``imported``. ``machine`` is not a producer of this record.
There is no ``run_id``. The id is a UUIDv5 over the restoration content.
``created_at`` is not an input.

This module does not write a project directory and does not author a
restoration into a store. P8 v1 does not author a scholarly restoration.

These records are internal. They are not a stable public API.
"""

from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from prw.identity import content_id

type RestorationProducer = Literal["human", "imported"]


def scholarly_restoration_id(
    *,
    supplied_content: str,
    editorial_convention: str,
    gap_region_ids: Sequence[uuid.UUID],
    grapheme_ids: Sequence[uuid.UUID],
    cited_hypothesis_ids: Sequence[uuid.UUID],
    producer: RestorationProducer,
    actor: str,
    created_at: str,
) -> uuid.UUID:
    """Return the content id. ``created_at`` is checked and is not hashed."""
    _require_timestamp(created_at)
    return content_id(
        _restoration_content(
            supplied_content=supplied_content,
            editorial_convention=editorial_convention,
            gap_region_ids=gap_region_ids,
            grapheme_ids=grapheme_ids,
            cited_hypothesis_ids=cited_hypothesis_ids,
            producer=producer,
            actor=actor,
        )
    )


@dataclass(frozen=True, slots=True)
class ScholarlyRestoration:
    """Supplied text. The class is ``hypothesis``. There is no run."""

    supplied_content: str
    editorial_convention: Literal["leiden"]
    gap_region_ids: tuple[uuid.UUID, ...]
    grapheme_ids: tuple[uuid.UUID, ...]
    cited_hypothesis_ids: tuple[uuid.UUID, ...]
    producer: RestorationProducer
    epistemic_class: Literal["hypothesis"]
    actor: str
    created_at: str
    id: uuid.UUID

    @classmethod
    def create(
        cls,
        *,
        supplied_content: str,
        gap_region_ids: Sequence[uuid.UUID],
        grapheme_ids: Sequence[uuid.UUID],
        cited_hypothesis_ids: Sequence[uuid.UUID],
        producer: RestorationProducer,
        actor: str,
        created_at: str,
        editorial_convention: str = "leiden",
    ) -> ScholarlyRestoration:
        """Build one in-memory restoration. This constructor does not write a store."""
        stored_content = _require_nfc(supplied_content)
        stored_convention = _require_leiden(editorial_convention)
        stored_gaps = _uuid_tuple(gap_region_ids, "gap_region_ids")
        stored_graphemes = _uuid_tuple(grapheme_ids, "grapheme_ids")
        stored_cited = _uuid_tuple(cited_hypothesis_ids, "cited_hypothesis_ids")
        stored_producer = _require_producer(producer)
        stored_actor = _require_text(actor, "actor")
        stored_created = _require_timestamp(created_at)
        return cls(
            supplied_content=stored_content,
            editorial_convention=stored_convention,
            gap_region_ids=stored_gaps,
            grapheme_ids=stored_graphemes,
            cited_hypothesis_ids=stored_cited,
            producer=stored_producer,
            epistemic_class="hypothesis",
            actor=stored_actor,
            created_at=stored_created,
            id=scholarly_restoration_id(
                supplied_content=stored_content,
                editorial_convention=stored_convention,
                gap_region_ids=stored_gaps,
                grapheme_ids=stored_graphemes,
                cited_hypothesis_ids=stored_cited,
                producer=stored_producer,
                actor=stored_actor,
                created_at=stored_created,
            ),
        )

    def content_mapping(self) -> dict[str, object]:
        """Restoration content. ``id`` and ``created_at`` are not inputs."""
        return _restoration_content(
            supplied_content=self.supplied_content,
            editorial_convention=self.editorial_convention,
            gap_region_ids=self.gap_region_ids,
            grapheme_ids=self.grapheme_ids,
            cited_hypothesis_ids=self.cited_hypothesis_ids,
            producer=self.producer,
            actor=self.actor,
        )

    def id_inputs(self) -> dict[str, object]:
        """The content the id hashes. ``created_at`` is not included."""
        return self.content_mapping()

    def __post_init__(self) -> None:
        if self.epistemic_class != "hypothesis":
            raise ValueError("A scholarly restoration's epistemic class is hypothesis.")
        _require_leiden(self.editorial_convention)
        _require_producer(self.producer)
        _require_nfc(self.supplied_content)
        _require_text(self.actor, "actor")
        _require_timestamp(self.created_at)
        _uuid_tuple(self.gap_region_ids, "gap_region_ids")
        _uuid_tuple(self.grapheme_ids, "grapheme_ids")
        _uuid_tuple(self.cited_hypothesis_ids, "cited_hypothesis_ids")
        expected = scholarly_restoration_id(
            supplied_content=self.supplied_content,
            editorial_convention=self.editorial_convention,
            gap_region_ids=self.gap_region_ids,
            grapheme_ids=self.grapheme_ids,
            cited_hypothesis_ids=self.cited_hypothesis_ids,
            producer=self.producer,
            actor=self.actor,
            created_at=self.created_at,
        )
        if self.id != expected:
            raise ValueError("ScholarlyRestoration.id does not match its content.")


def _restoration_content(
    *,
    supplied_content: str,
    editorial_convention: str,
    gap_region_ids: Sequence[uuid.UUID],
    grapheme_ids: Sequence[uuid.UUID],
    cited_hypothesis_ids: Sequence[uuid.UUID],
    producer: RestorationProducer,
    actor: str,
) -> dict[str, object]:
    return {
        "supplied_content": _require_nfc(supplied_content),
        "editorial_convention": _require_leiden(editorial_convention),
        "gap_region_ids": list(_uuid_tuple(gap_region_ids, "gap_region_ids")),
        "grapheme_ids": list(_uuid_tuple(grapheme_ids, "grapheme_ids")),
        "cited_hypothesis_ids": list(
            _uuid_tuple(cited_hypothesis_ids, "cited_hypothesis_ids")
        ),
        "producer": _require_producer(producer),
        "epistemic_class": "hypothesis",
        "actor": _require_text(actor, "actor"),
    }


def _require_nfc(value: object) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError("supplied_content is stored in Unicode NFC.")
    if unicodedata.normalize("NFC", value) != value:
        raise ValueError("supplied_content is stored in Unicode NFC.")
    return value


def _require_leiden(value: object) -> Literal["leiden"]:
    if value != "leiden":
        raise ValueError("editorial_convention is leiden.")
    return "leiden"


def _require_producer(value: object) -> RestorationProducer:
    if value == "machine":
        raise ValueError("machine is not a producer of a scholarly restoration.")
    if value == "human" or value == "imported":
        return value
    raise ValueError("A scholarly restoration producer is human or imported.")


def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{label} is required.")
    return value


def _uuid_tuple(value: object, label: str) -> tuple[uuid.UUID, ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise TypeError(f"{label} is a list of UUIDs.")
    stored: list[uuid.UUID] = []
    for item in value:
        if not isinstance(item, uuid.UUID):
            raise TypeError(f"{label} is a list of UUIDs.")
        stored.append(item)
    return tuple(stored)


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
