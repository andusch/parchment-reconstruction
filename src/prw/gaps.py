"""Gap regions on a page hypothesis.

``GapRegion`` follows ``docs/DATA_MODEL.md``. The epistemic class is
``hypothesis``. A gap is not a grapheme status. ``missing`` is not a
grapheme status. Geometry and extent stay the JSON values the schema
already stores. This module does not label a gap as absent support,
absent ink, or an editorial lacuna. This module does not write a
project directory.

The id is a UUIDv5 over the run id, the assembly id, and the gap
content when ``run_id`` is set. Otherwise it is a UUIDv5 over the
assembly id and the gap content. An omitted ``run_id`` is absent.

These records are internal. They are not a stable public API.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from prw.identity import content_id

type Producer = Literal["human", "machine", "imported"]
type JsonValue = (
    str | int | float | bool | tuple["JsonValue", ...] | dict[str, "JsonValue"]
)


def gap_region_id(
    *,
    run_id: uuid.UUID | None,
    assembly_id: uuid.UUID,
    geometry: object,
    extent: object,
    uncertainty: float,
    frame_id: uuid.UUID,
    producer: Producer,
) -> uuid.UUID:
    """Return the content id named by ``docs/DATA_MODEL.md``."""
    content = _gap_content(
        geometry=geometry,
        extent=extent,
        uncertainty=uncertainty,
        frame_id=frame_id,
        producer=producer,
    )
    stored_assembly = _require_uuid(assembly_id, "assembly_id")
    if run_id is None:
        return content_id([stored_assembly, content])
    return content_id([_require_uuid(run_id, "run_id"), stored_assembly, content])


@dataclass(frozen=True, slots=True)
class GapRegion:
    """One gap on a page hypothesis. The class is ``hypothesis``.

    ``run_id`` is omitted for a human gap. When a run produced the gap,
    ``run_id`` is stored and the id includes it.
    """

    assembly_id: uuid.UUID
    geometry: JsonValue
    extent: JsonValue
    uncertainty: float
    frame_id: uuid.UUID
    producer: Producer
    epistemic_class: Literal["hypothesis"]
    id: uuid.UUID
    run_id: uuid.UUID | None = None

    @classmethod
    def create(
        cls,
        *,
        assembly_id: uuid.UUID,
        geometry: object,
        extent: object,
        uncertainty: float,
        frame_id: uuid.UUID,
        producer: Producer,
        run_id: uuid.UUID | None = None,
    ) -> GapRegion:
        """Build one in-memory gap. This constructor does not write a store."""
        stored_run = None if run_id is None else _require_uuid(run_id, "run_id")
        stored_assembly = _require_uuid(assembly_id, "assembly_id")
        stored_geometry = _json_value(geometry, "geometry")
        stored_extent = _json_value(extent, "extent")
        stored_uncertainty = _finite(uncertainty, "uncertainty")
        stored_frame = _require_uuid(frame_id, "frame_id")
        stored_producer = _require_producer(producer)
        return cls(
            assembly_id=stored_assembly,
            geometry=stored_geometry,
            extent=stored_extent,
            uncertainty=stored_uncertainty,
            frame_id=stored_frame,
            producer=stored_producer,
            epistemic_class="hypothesis",
            id=gap_region_id(
                run_id=stored_run,
                assembly_id=stored_assembly,
                geometry=stored_geometry,
                extent=stored_extent,
                uncertainty=stored_uncertainty,
                frame_id=stored_frame,
                producer=stored_producer,
            ),
            run_id=stored_run,
        )

    def gap_content(self) -> dict[str, object]:
        """Gap content hashed with the assembly id. ``id`` and ``run_id`` stay out."""
        return _gap_content(
            geometry=self.geometry,
            extent=self.extent,
            uncertainty=self.uncertainty,
            frame_id=self.frame_id,
            producer=self.producer,
        )

    def id_inputs(self) -> list[object]:
        """Run id, assembly id, and gap content when a run exists."""
        content = self.gap_content()
        if self.run_id is None:
            return [self.assembly_id, content]
        return [self.run_id, self.assembly_id, content]

    def __post_init__(self) -> None:
        if self.epistemic_class != "hypothesis":
            raise ValueError("A gap region's epistemic class is hypothesis.")
        _require_producer(self.producer)
        if self.producer == "human" and self.run_id is not None:
            raise ValueError("A human gap has no run.")
        if self.producer == "machine" and self.run_id is None:
            raise ValueError("A machine gap has a run.")
        _require_uuid(self.assembly_id, "assembly_id")
        _require_uuid(self.frame_id, "frame_id")
        if self.run_id is not None:
            _require_uuid(self.run_id, "run_id")
        _json_value(self.geometry, "geometry")
        _json_value(self.extent, "extent")
        _finite(self.uncertainty, "uncertainty")
        expected = gap_region_id(
            run_id=self.run_id,
            assembly_id=self.assembly_id,
            geometry=self.geometry,
            extent=self.extent,
            uncertainty=self.uncertainty,
            frame_id=self.frame_id,
            producer=self.producer,
        )
        if self.id != expected:
            raise ValueError("GapRegion.id does not match its content.")


def _gap_content(
    *,
    geometry: object,
    extent: object,
    uncertainty: float,
    frame_id: uuid.UUID,
    producer: Producer,
) -> dict[str, object]:
    return {
        "geometry": _json_value(geometry, "geometry"),
        "extent": _json_value(extent, "extent"),
        "uncertainty": _finite(uncertainty, "uncertainty"),
        "frame_id": _require_uuid(frame_id, "frame_id"),
        "producer": _require_producer(producer),
        "epistemic_class": "hypothesis",
    }


def _json_value(value: object, label: str) -> JsonValue:
    if value is None:
        raise ValueError(f"{label} is JSON. An omitted field is absent, not null.")
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{label} is a finite JSON number.")
        return value
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        stored: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{label} object keys are strings.")
            stored[key] = _json_value(item, label)
        return stored
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return tuple(_json_value(item, label) for item in value)
    raise TypeError(f"{label} is a JSON value.")


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{label} is a finite number.")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} is a finite number.")
    return number


def _require_uuid(value: object, label: str) -> uuid.UUID:
    if not isinstance(value, uuid.UUID):
        raise TypeError(f"{label} is a UUID.")
    return value


def _require_producer(value: object) -> Producer:
    if value == "human" or value == "machine" or value == "imported":
        return value
    raise ValueError("A gap producer is human, machine, or imported.")
