"""Text-line rows and one order of those rows.

``TextLineHypothesis`` and ``TextLineOrder`` follow ``docs/DATA_MODEL.md``.
The epistemic class is ``interpretation``. A human line has no run. A
machine line has a run and an envelope. This module does not detect lines
and does not read an image.

These records are internal. They are not a stable public API, and they do
not write a project directory.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from prw.identity import content_id

type Point = tuple[float, float]
type Producer = Literal["human", "machine"]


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
    return (_coordinate(value[0]), _coordinate(value[1]))


def _polyline(
    vertices: Sequence[object], *, minimum: int, label: str
) -> tuple[Point, ...]:
    if isinstance(vertices, str | bytes):
        raise TypeError(f"A {label} is ordered vertices.")
    points = tuple(_point(vertex) for vertex in vertices)
    if len(points) < minimum:
        raise ValueError(f"A {label} has at least {minimum} vertices.")
    return points


def _require_uuid(value: object, label: str) -> uuid.UUID:
    if not isinstance(value, uuid.UUID):
        raise TypeError(f"{label} is a UUID.")
    return value


def _require_actor(value: object, label: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{label} is set on a human text line.")
    return value


def _line_content(
    *,
    fragment_id: uuid.UUID,
    outline_revision_id: uuid.UUID,
    frame_id: uuid.UUID,
    baseline: tuple[Point, ...],
    region: tuple[Point, ...],
    producer: Producer,
    operator_id: str | None,
    session_id: str | None,
    provenance_id: uuid.UUID | None,
) -> dict[str, Any]:
    content: dict[str, Any] = {
        "baseline": baseline,
        "epistemic_class": "interpretation",
        "fragment_id": fragment_id,
        "frame_id": frame_id,
        "outline_revision_id": outline_revision_id,
        "producer": producer,
        "region": region,
    }
    if operator_id is not None:
        content["operator_id"] = operator_id
    if provenance_id is not None:
        content["provenance_id"] = provenance_id
    if session_id is not None:
        content["session_id"] = session_id
    return content


def _order_content(
    *,
    fragment_id: uuid.UUID,
    order_alternatives: tuple[tuple[uuid.UUID, ...], ...],
    producer: Producer,
    operator_id: str | None,
    session_id: str | None,
    provenance_id: uuid.UUID | None,
) -> dict[str, Any]:
    content: dict[str, Any] = {
        "epistemic_class": "interpretation",
        "fragment_id": fragment_id,
        "order_alternatives": order_alternatives,
        "producer": producer,
    }
    if operator_id is not None:
        content["operator_id"] = operator_id
    if provenance_id is not None:
        content["provenance_id"] = provenance_id
    if session_id is not None:
        content["session_id"] = session_id
    return content


def _sequences(
    order_alternatives: Sequence[Sequence[uuid.UUID]],
) -> tuple[tuple[uuid.UUID, ...], ...]:
    if isinstance(order_alternatives, str | bytes) or not isinstance(
        order_alternatives, Sequence
    ):
        raise TypeError("order_alternatives is a list of line-id sequences.")
    if not order_alternatives:
        raise ValueError("A text-line order has at least one sequence.")
    stored: list[tuple[uuid.UUID, ...]] = []
    for sequence in order_alternatives:
        if isinstance(sequence, str | bytes) or not isinstance(sequence, Sequence):
            raise TypeError("A text-line sequence is a list of line ids.")
        ids = tuple(_require_uuid(item, "order_alternatives") for item in sequence)
        if not ids:
            raise ValueError("A text-line sequence cites at least one line.")
        if len(set(ids)) != len(ids):
            raise ValueError("A text-line sequence cites each line once.")
        stored.append(ids)
    return tuple(stored)


@dataclass(frozen=True, slots=True)
class TextLineHypothesis:
    """One line. The row stores no order index.

    The baseline and the region are in ``fragment_local_mm``. The epistemic
    class is ``interpretation``.
    """

    fragment_id: uuid.UUID
    outline_revision_id: uuid.UUID
    frame_id: uuid.UUID
    baseline: tuple[Point, ...]
    region: tuple[Point, ...]
    producer: Producer
    epistemic_class: Literal["interpretation"]
    id: uuid.UUID
    run_id: uuid.UUID | None = None
    operator_id: str | None = None
    session_id: str | None = None
    provenance_id: uuid.UUID | None = None

    @classmethod
    def create_human(
        cls,
        *,
        fragment_id: uuid.UUID,
        outline_revision_id: uuid.UUID,
        frame_id: uuid.UUID,
        baseline: Sequence[object],
        region: Sequence[object],
        operator_id: str,
        session_id: str,
    ) -> TextLineHypothesis:
        """Build one human line. There is no run and no envelope."""
        stored_fragment = _require_uuid(fragment_id, "fragment_id")
        stored_outline = _require_uuid(outline_revision_id, "outline_revision_id")
        stored_frame = _require_uuid(frame_id, "frame_id")
        stored_baseline = _polyline(baseline, minimum=2, label="baseline")
        stored_region = _polyline(region, minimum=3, label="region")
        stored_operator = _require_actor(operator_id, "operator_id")
        stored_session = _require_actor(session_id, "session_id")
        content = _line_content(
            fragment_id=stored_fragment,
            outline_revision_id=stored_outline,
            frame_id=stored_frame,
            baseline=stored_baseline,
            region=stored_region,
            producer="human",
            operator_id=stored_operator,
            session_id=stored_session,
            provenance_id=None,
        )
        return cls(
            fragment_id=stored_fragment,
            outline_revision_id=stored_outline,
            frame_id=stored_frame,
            baseline=stored_baseline,
            region=stored_region,
            producer="human",
            epistemic_class="interpretation",
            id=content_id(content),
            operator_id=stored_operator,
            session_id=stored_session,
        )

    @classmethod
    def create(
        cls,
        *,
        fragment_id: uuid.UUID,
        outline_revision_id: uuid.UUID,
        frame_id: uuid.UUID,
        baseline: Sequence[object],
        region: Sequence[object],
        run_id: uuid.UUID,
        provenance_id: uuid.UUID,
    ) -> TextLineHypothesis:
        """Build one machine line. This constructor does not detect a line."""
        stored_fragment = _require_uuid(fragment_id, "fragment_id")
        stored_outline = _require_uuid(outline_revision_id, "outline_revision_id")
        stored_frame = _require_uuid(frame_id, "frame_id")
        stored_baseline = _polyline(baseline, minimum=2, label="baseline")
        stored_region = _polyline(region, minimum=3, label="region")
        stored_run = _require_uuid(run_id, "run_id")
        stored_provenance = _require_uuid(provenance_id, "provenance_id")
        content = _line_content(
            fragment_id=stored_fragment,
            outline_revision_id=stored_outline,
            frame_id=stored_frame,
            baseline=stored_baseline,
            region=stored_region,
            producer="machine",
            operator_id=None,
            session_id=None,
            provenance_id=stored_provenance,
        )
        return cls(
            fragment_id=stored_fragment,
            outline_revision_id=stored_outline,
            frame_id=stored_frame,
            baseline=stored_baseline,
            region=stored_region,
            producer="machine",
            epistemic_class="interpretation",
            id=content_id([stored_run, content]),
            run_id=stored_run,
            provenance_id=stored_provenance,
        )

    def content_mapping(self) -> dict[str, Any]:
        """Line identity. An absent run, operator, or envelope is omitted."""
        return _line_content(
            fragment_id=self.fragment_id,
            outline_revision_id=self.outline_revision_id,
            frame_id=self.frame_id,
            baseline=self.baseline,
            region=self.region,
            producer=self.producer,
            operator_id=self.operator_id,
            session_id=self.session_id,
            provenance_id=self.provenance_id,
        )

    def id_inputs(self) -> dict[str, Any] | list[Any]:
        """Run id and content when a run exists. Otherwise the content alone."""
        content = self.content_mapping()
        if self.run_id is None:
            return content
        return [self.run_id, content]

    def __post_init__(self) -> None:
        if self.epistemic_class != "interpretation":
            raise ValueError("A text line's epistemic class is interpretation.")
        if self.producer == "human":
            if self.run_id is not None or self.provenance_id is not None:
                raise ValueError("A human text line has no run.")
            if not self.operator_id or not self.session_id:
                raise ValueError("A human text line sets operator_id and session_id.")
        elif self.producer == "machine":
            if self.run_id is None or self.provenance_id is None:
                raise ValueError("A machine text line has a run and an envelope.")
            if self.operator_id is not None or self.session_id is not None:
                raise ValueError("A machine text line has producer machine.")
        else:
            raise ValueError("A text-line producer is human or machine.")
        if len(self.baseline) < 2:
            raise ValueError("A baseline has at least 2 vertices.")
        if len(self.region) < 3:
            raise ValueError("A region has at least 3 vertices.")
        if self.id != content_id(self.id_inputs()):
            raise ValueError("TextLineHypothesis.id does not match its content.")


@dataclass(frozen=True, slots=True)
class TextLineOrder:
    """Ranked sequences of line ids. A line row has no order index.

    The epistemic class is ``interpretation``. The line rows are created
    first, so this id does not define the line ids it cites.
    """

    fragment_id: uuid.UUID
    order_alternatives: tuple[tuple[uuid.UUID, ...], ...]
    producer: Producer
    epistemic_class: Literal["interpretation"]
    id: uuid.UUID
    run_id: uuid.UUID | None = None
    operator_id: str | None = None
    session_id: str | None = None
    provenance_id: uuid.UUID | None = None

    @classmethod
    def create_human(
        cls,
        *,
        fragment_id: uuid.UUID,
        order_alternatives: Sequence[Sequence[uuid.UUID]],
        operator_id: str,
        session_id: str,
    ) -> TextLineOrder:
        """Build one human order. There is no run and no envelope."""
        stored_fragment = _require_uuid(fragment_id, "fragment_id")
        stored_order = _sequences(order_alternatives)
        stored_operator = _require_actor(operator_id, "operator_id")
        stored_session = _require_actor(session_id, "session_id")
        content = _order_content(
            fragment_id=stored_fragment,
            order_alternatives=stored_order,
            producer="human",
            operator_id=stored_operator,
            session_id=stored_session,
            provenance_id=None,
        )
        return cls(
            fragment_id=stored_fragment,
            order_alternatives=stored_order,
            producer="human",
            epistemic_class="interpretation",
            id=content_id(content),
            operator_id=stored_operator,
            session_id=stored_session,
        )

    @classmethod
    def create(
        cls,
        *,
        fragment_id: uuid.UUID,
        order_alternatives: Sequence[Sequence[uuid.UUID]],
        run_id: uuid.UUID,
        provenance_id: uuid.UUID,
    ) -> TextLineOrder:
        """Build one machine order. This constructor does not detect lines."""
        stored_fragment = _require_uuid(fragment_id, "fragment_id")
        stored_order = _sequences(order_alternatives)
        stored_run = _require_uuid(run_id, "run_id")
        stored_provenance = _require_uuid(provenance_id, "provenance_id")
        content = _order_content(
            fragment_id=stored_fragment,
            order_alternatives=stored_order,
            producer="machine",
            operator_id=None,
            session_id=None,
            provenance_id=stored_provenance,
        )
        return cls(
            fragment_id=stored_fragment,
            order_alternatives=stored_order,
            producer="machine",
            epistemic_class="interpretation",
            id=content_id([stored_run, content]),
            run_id=stored_run,
            provenance_id=stored_provenance,
        )

    def content_mapping(self) -> dict[str, Any]:
        """Order identity. An absent run, operator, or envelope is omitted."""
        return _order_content(
            fragment_id=self.fragment_id,
            order_alternatives=self.order_alternatives,
            producer=self.producer,
            operator_id=self.operator_id,
            session_id=self.session_id,
            provenance_id=self.provenance_id,
        )

    def id_inputs(self) -> dict[str, Any] | list[Any]:
        """Run id and content when a run exists. Otherwise the content alone."""
        content = self.content_mapping()
        if self.run_id is None:
            return content
        return [self.run_id, content]

    def __post_init__(self) -> None:
        if self.epistemic_class != "interpretation":
            raise ValueError("A text-line order's epistemic class is interpretation.")
        if self.producer == "human":
            if self.run_id is not None or self.provenance_id is not None:
                raise ValueError("A human text-line order has no run.")
            if not self.operator_id or not self.session_id:
                raise ValueError(
                    "A human text-line order sets operator_id and session_id."
                )
        elif self.producer == "machine":
            if self.run_id is None or self.provenance_id is None:
                raise ValueError("A machine text-line order has a run and an envelope.")
            if self.operator_id is not None or self.session_id is not None:
                raise ValueError("A machine text-line order has producer machine.")
        else:
            raise ValueError("A text-line order producer is human or machine.")
        if not self.order_alternatives:
            raise ValueError("A text-line order has at least one sequence.")
        if self.id != content_id(self.id_inputs()):
            raise ValueError("TextLineOrder.id does not match its content.")
