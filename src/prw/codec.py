"""Canonical-JSON codec for the records that exist in memory today.

``encode`` writes one record as the canonical JSON of its stored row: every
dataclass field, with an omitted optional field absent and never null. The
canonical form is the one in ``prw.identity`` (UTF-8, sorted keys, no
insignificant whitespace). ``decode`` reads those bytes back into the same
record type. The bytes a content id is computed from are a subset of the
row, and ``hashed_bytes`` returns exactly that subset for a record whose id
is content-derived. Timestamps and other non-hashed fields are part of the
row and stay outside the hashed bytes, as ``docs/DATA_MODEL.md`` requires.

The codec is strict. An unknown kind raises ``UnknownKindError``. Input that
is not valid UTF-8 JSON, repeats a key, carries a field the record does not
have, lacks a required field, has a value of the wrong type or vocabulary,
fails the record's own id check, or is not the canonical encoding of the
record it decodes to raises ``MalformedRecordError``. Nothing falls back.

A field list is read from the record dataclass, so a field added later is
encoded and decoded without a codec edit. A new record type is not picked up
silently: it needs an entry in ``_KINDS``, and a test fails until it has one.

The codec reads no file, opens no store, and imports no Qt. These helpers are
internal. They are not a stable public API, and they do not define a project
directory. Benchmark labels are not records of this codec.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import types
import typing
import uuid
from collections.abc import Callable
from typing import Any, Final, Literal, get_args, get_origin, get_type_hints

from prw.frames import CoordinateFrame, PageFrame
from prw.gaps import GapRegion, JsonValue
from prw.identity import canonical_json_bytes
from prw.ingest import IntegrityFailure, VerifiedBytes
from prw.joins import EdgeArc, JoinHypothesis, RigidTransform
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.provenance import (
    AlgorithmRun,
    AssemblyContent,
    ProvenanceEnvelope,
    StatusEvent,
    run_id_inputs,
)
from prw.readings import GraphemeHypothesis, ReadingHypothesis
from prw.reconstructions import WorkingReconstruction
from prw.restorations import ScholarlyRestoration
from prw.review import ValidationDecision
from prw.scale import CalibrationObservation, CalibrationTransform
from prw.screening import ScreeningEvent
from prw.text_lines import TextLineHypothesis, TextLineOrder

type Record = (
    VerifiedBytes
    | IntegrityFailure
    | CoordinateFrame
    | PageFrame
    | CalibrationTransform
    | CalibrationObservation
    | Fragment
    | FragmentOutlineRevision
    | EdgeArc
    | RigidTransform
    | JoinHypothesis
    | AssemblyContent
    | ReadingHypothesis
    | GraphemeHypothesis
    | TextLineHypothesis
    | TextLineOrder
    | ScreeningEvent
    | ProvenanceEnvelope
    | AlgorithmRun
    | StatusEvent
    | ValidationDecision
    | WorkingReconstruction
    | GapRegion
    | ScholarlyRestoration
)


class CodecError(ValueError):
    """Base class for every codec refusal."""


class UnknownKindError(CodecError):
    """The kind, or the type of the record, is not in the codec."""


class MalformedRecordError(CodecError):
    """The bytes are not the canonical encoding of a valid record."""


@dataclasses.dataclass(frozen=True, slots=True)
class _Kind:
    name: str
    record_type: type
    hashed_name: Callable[[Any], object] | None


def _content_mapping(record: Any) -> object:
    return record.content_mapping()


def _id_inputs(record: Any) -> object:
    return record.id_inputs()


def _reading_name(record: ReadingHypothesis) -> object:
    return record.id_inputs()


def _grapheme_name(record: GraphemeHypothesis) -> object:
    return record.id_inputs()


def _text_line_name(record: TextLineHypothesis) -> object:
    return record.id_inputs()


def _text_line_order_name(record: TextLineOrder) -> object:
    return record.id_inputs()


def _run_name(record: AlgorithmRun) -> object:
    return run_id_inputs(record.provenance, record.status, record.attempt_id)


def _content_hash_name(record: VerifiedBytes) -> object:
    return record.content_hash


def _reconstruction_name(record: WorkingReconstruction) -> object:
    return record.id_inputs()


def _gap_name(record: GapRegion) -> object:
    return record.id_inputs()


def _restoration_content_name(record: ScholarlyRestoration) -> object:
    return record.id_inputs()


_KINDS: Final[tuple[_Kind, ...]] = (
    _Kind("verified_bytes", VerifiedBytes, _content_hash_name),
    _Kind("integrity_failure", IntegrityFailure, None),
    _Kind("coordinate_frame", CoordinateFrame, _content_mapping),
    _Kind("page_frame", PageFrame, _content_mapping),
    _Kind("calibration_transform", CalibrationTransform, _content_mapping),
    _Kind("calibration_observation", CalibrationObservation, _content_mapping),
    _Kind("fragment", Fragment, _id_inputs),
    _Kind("fragment_outline_revision", FragmentOutlineRevision, _id_inputs),
    _Kind("edge_arc", EdgeArc, _id_inputs),
    _Kind("rigid_transform", RigidTransform, _content_mapping),
    _Kind("join_hypothesis", JoinHypothesis, _id_inputs),
    _Kind("assembly_content", AssemblyContent, _id_inputs),
    _Kind("reading_hypothesis", ReadingHypothesis, _reading_name),
    _Kind("grapheme_hypothesis", GraphemeHypothesis, _grapheme_name),
    _Kind("text_line_hypothesis", TextLineHypothesis, _text_line_name),
    _Kind("text_line_order", TextLineOrder, _text_line_order_name),
    _Kind("screening_event", ScreeningEvent, _id_inputs),
    _Kind("provenance_envelope", ProvenanceEnvelope, _content_mapping),
    _Kind("algorithm_run", AlgorithmRun, _run_name),
    _Kind("status_event", StatusEvent, None),
    _Kind("validation_decision", ValidationDecision, None),
    _Kind("working_reconstruction", WorkingReconstruction, _reconstruction_name),
    _Kind("gap_region", GapRegion, _gap_name),
    _Kind("scholarly_restoration", ScholarlyRestoration, _restoration_content_name),
)

_BY_NAME: Final[dict[str, _Kind]] = {item.name: item for item in _KINDS}
_BY_TYPE: Final[dict[type, _Kind]] = {item.record_type: item for item in _KINDS}

RECORD_KINDS: Final[tuple[str, ...]] = tuple(item.name for item in _KINDS)
RECORD_TYPES: Final[tuple[type, ...]] = tuple(item.record_type for item in _KINDS)


def kind_of(record: Record) -> str:
    """Return the codec kind of ``record``. An unlisted type is refused."""
    return _kind_for_record(record).name


def encode(record: Record) -> bytes:
    """Return the canonical JSON bytes of ``record``'s stored row."""
    kind = _kind_for_record(record)
    try:
        return canonical_json_bytes(_plain(record))
    except (TypeError, ValueError) as exc:
        raise MalformedRecordError(f"A {kind.name} cannot be encoded: {exc}") from exc


def decode(kind: str, data: bytes) -> Record:
    """Return the record ``data`` encodes, as the type named by ``kind``.

    ``data`` must be the canonical encoding of the record it decodes to. The
    record's own constructor check recomputes its content-derived id.
    """
    entry = _BY_NAME.get(kind) if isinstance(kind, str) else None
    if entry is None:
        raise UnknownKindError(f"{kind!r} is not a record kind.")
    if not isinstance(data, bytes):
        raise MalformedRecordError(f"A {entry.name} is encoded as bytes.")
    parsed = _parse(entry, data)
    record: Record = _decode_fields(entry.record_type, parsed, entry.name)
    if encode(record) != data:
        raise MalformedRecordError(
            f"The bytes are not the canonical encoding of the {entry.name} "
            "they decode to."
        )
    return record


def decode_as[RecordT](record_type: type[RecordT], data: bytes) -> RecordT:
    """Decode ``data`` as ``record_type`` and return it with that static type."""
    entry = _BY_TYPE.get(record_type)
    if entry is None:
        raise UnknownKindError(f"{record_type.__name__} is not a record type.")
    record = decode(entry.name, data)
    if not isinstance(record, record_type):
        raise MalformedRecordError(f"The bytes decode to a {entry.name}.")
    return record


def hashed_bytes(record: Record) -> bytes | None:
    """Return the canonical bytes the record's content id is computed from.

    The id is the UUIDv5, in the URL namespace, of these bytes read as UTF-8.
    A record whose id is random (an integrity failure, a status event, a
    validation decision) has no such bytes and returns ``None``.
    """
    kind = _kind_for_record(record)
    if kind.hashed_name is None:
        return None
    return canonical_json_bytes(kind.hashed_name(record))


def _kind_for_record(record: object) -> _Kind:
    entry = _BY_TYPE.get(type(record))
    if entry is None:
        raise UnknownKindError(f"{type(record).__name__} is not a record type.")
    return entry


def _plain(value: object) -> object:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            item.name: _plain(getattr(value, item.name))
            for item in dataclasses.fields(value)
        }
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_plain(item) for item in value]
    return value


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError(f"The key {key!r} is repeated.")
        found[key] = value
    return found


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON number.")


def _parse(entry: _Kind, data: bytes) -> dict[str, Any]:
    try:
        text = data.decode("utf-8")
        parsed = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError) as exc:
        raise MalformedRecordError(
            f"A {entry.name} is canonical UTF-8 JSON: {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise MalformedRecordError(f"A {entry.name} is a JSON object.")
    return parsed


@functools.cache
def _hints(record_type: type) -> dict[str, Any]:
    return get_type_hints(record_type)


def _unwrap_optional(hint: Any) -> tuple[Any, bool]:
    if get_origin(hint) in (typing.Union, types.UnionType):
        arms = [arm for arm in get_args(hint) if arm is not type(None)]
        if len(arms) < len(get_args(hint)) and len(arms) == 1:
            return arms[0], True
    return hint, False


def _decode_fields(record_type: type, mapping: object, where: str) -> Any:
    if not isinstance(mapping, dict):
        raise MalformedRecordError(f"{where} is a JSON object.")
    hints = _hints(record_type)
    names = [item.name for item in dataclasses.fields(record_type)]
    unknown = sorted(set(mapping) - set(names))
    if unknown:
        raise MalformedRecordError(f"{where} has no field {unknown[0]!r}.")
    kwargs: dict[str, Any] = {}
    for name in names:
        inner, optional = _unwrap_optional(hints[name])
        if name not in mapping:
            if not optional:
                raise MalformedRecordError(f"{where} requires {name!r}.")
            kwargs[name] = None
            continue
        kwargs[name] = _decode_value(inner, mapping[name], f"{where}.{name}")
    try:
        return record_type(**kwargs)
    except (TypeError, ValueError) as exc:
        raise MalformedRecordError(f"{where} is not a valid record: {exc}") from exc


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _decode_value(hint: Any, value: object, where: str) -> Any:
    if hint is JsonValue or (
        isinstance(hint, typing.TypeAliasType) and hint.__name__ == "JsonValue"
    ):
        return _decode_json(value, where)
    if isinstance(hint, typing.TypeAliasType):
        return _decode_value(hint.__value__, value, where)
    origin = get_origin(hint)
    if hint is uuid.UUID:
        if not isinstance(value, str):
            raise MalformedRecordError(f"{where} is a UUID string.")
        try:
            return uuid.UUID(value)
        except ValueError as exc:
            raise MalformedRecordError(f"{where} is a UUID string.") from exc
    if hint is str:
        if not isinstance(value, str):
            raise MalformedRecordError(f"{where} is a string.")
        return value
    if hint is int:
        if not isinstance(value, int) or isinstance(value, bool):
            raise MalformedRecordError(f"{where} is an integer.")
        return value
    if hint is float or (
        origin in (typing.Union, types.UnionType) and _is_number_arm(hint)
    ):
        if not _is_number(value):
            raise MalformedRecordError(f"{where} is a number.")
        return value
    if origin is Literal:
        allowed = get_args(hint)
        if not any(type(value) is type(item) and value == item for item in allowed):
            raise MalformedRecordError(f"{where} is one of {list(allowed)!r}.")
        return value
    if origin is tuple:
        return _decode_tuple(hint, value, where)
    if isinstance(hint, type) and dataclasses.is_dataclass(hint):
        return _decode_fields(hint, value, where)
    raise TypeError(f"The codec has no rule for the field type {hint!r}.")


def _is_number_arm(hint: Any) -> bool:
    return set(get_args(hint)) == {int, float}


def _decode_json(value: object, where: str) -> JsonValue:
    if value is None:
        raise MalformedRecordError(
            f"{where} is JSON. An omitted field is absent, not null."
        )
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return tuple(
            _decode_json(item, f"{where}[{index}]") for index, item in enumerate(value)
        )
    if isinstance(value, dict):
        decoded: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise MalformedRecordError(f"{where} object keys are strings.")
            decoded[key] = _decode_json(item, f"{where}.{key}")
        return decoded
    raise MalformedRecordError(f"{where} is a JSON value.")


def _decode_tuple(hint: Any, value: object, where: str) -> tuple[Any, ...]:
    if not isinstance(value, list):
        raise MalformedRecordError(f"{where} is a JSON array.")
    arms = get_args(hint)
    if len(arms) == 2 and arms[1] is Ellipsis:
        return tuple(
            _decode_value(arms[0], item, f"{where}[{index}]")
            for index, item in enumerate(value)
        )
    if len(value) != len(arms):
        raise MalformedRecordError(f"{where} has {len(arms)} entries.")
    return tuple(
        _decode_value(arm, item, f"{where}[{index}]")
        for index, (arm, item) in enumerate(zip(arms, value, strict=True))
    )
