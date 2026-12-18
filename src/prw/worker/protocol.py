"""JSON-lines protocol for the worker process. Version 1.

The client sends one canonical JSON object per line: a job
``{v, id, job, params}`` or a cancel ``{cancel: id}``. The worker sends
``started``, ``progress``, ``result``, ``failure``, and ``cancelled``.
Record payloads are canonical JSON from ``prw.codec``. Pixel bytes never
cross. stderr, when it is written, is a job id and an optional ``sha256:``
digest. There is no POSIX signal in this protocol.

These helpers are internal. They are not a stable public API.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from prw.codec import (
    MalformedRecordError,
    UnknownKindError,
    decode,
    encode,
    kind_of,
)
from prw.identity import canonical_json

PROTOCOL_VERSION = 1
WORKER_TERMINATED = "worker_terminated"
BOUNDARY_LISTEN_S = 0.1

_STDERR_LINE = re.compile(
    r"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"( sha256:[0-9a-f]{64})?\Z"
)


class ProtocolError(ValueError):
    """A worker message is not protocol version 1."""


def dumps(message: Mapping[str, Any]) -> str:
    """Canonical JSON for one protocol object. No trailing newline."""
    return canonical_json(dict(message))


def loads(line: str) -> dict[str, Any]:
    """Parse one protocol line. The text must already be canonical.

    A trailing CR LF is the line ending a Windows text-mode pipe writes.
    It is not part of the JSON, and ``QProcess`` does not strip it.
    """
    stripped = line.strip("\r\n")
    try:
        parsed = json.loads(
            stripped,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError) as exc:
        raise ProtocolError("A worker message is canonical UTF-8 JSON.") from exc
    if not isinstance(parsed, dict):
        raise ProtocolError("A worker message is a JSON object.")
    if canonical_json(parsed) != stripped:
        raise ProtocolError("A worker message is canonical JSON.")
    return parsed


def stderr_line(job_id: str, digest: str | None = None) -> str:
    """One stderr line: the job id, and a hash when one applies."""
    line = job_id if digest is None else f"{job_id} {digest}"
    if _STDERR_LINE.fullmatch(line) is None:
        raise ProtocolError("stderr carries a job id and an optional sha256 digest.")
    return line


def stderr_is_ids_and_hashes(text: str) -> bool:
    """True when every stderr line is a job id and an optional digest."""
    if text == "":
        return True
    return all(_STDERR_LINE.fullmatch(line) is not None for line in text.splitlines())


def encode_records(records: Sequence[object]) -> list[dict[str, str]]:
    """Codec encodings of ``records``, in order."""
    encoded: list[dict[str, str]] = []
    for record in records:
        try:
            encoded.append(
                {
                    "encoding": encode(record).decode("utf-8"),  # type: ignore[arg-type]
                    "kind": kind_of(record),  # type: ignore[arg-type]
                }
            )
        except (MalformedRecordError, UnknownKindError) as exc:
            raise ProtocolError(
                f"A worker result record did not encode: {exc}"
            ) from exc
    return encoded


def decode_records(items: object) -> tuple[object, ...]:
    """Decode the ``records`` array of a worker message."""
    if not isinstance(items, list):
        raise ProtocolError("records is a list.")
    decoded: list[object] = []
    for item in items:
        if not isinstance(item, dict):
            raise ProtocolError("A record is an object.")
        kind = item.get("kind")
        encoding = item.get("encoding")
        if not isinstance(kind, str) or not isinstance(encoding, str):
            raise ProtocolError("A record encoding is text.")
        if set(item) != {"encoding", "kind"}:
            raise ProtocolError("A record has kind and encoding.")
        try:
            decoded.append(decode(kind, encoding.encode("utf-8")))
        except (MalformedRecordError, UnknownKindError) as exc:
            raise ProtocolError(
                f"A worker result record did not decode: {exc}"
            ) from exc
    return tuple(decoded)


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError(f"The key {key!r} is repeated.")
        found[key] = value
    return found


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON number.")
