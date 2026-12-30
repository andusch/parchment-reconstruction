"""Ingest caller-supplied bytes.

``SourceImage`` and ``IntegrityFailure`` are defined in
``docs/DATA_MODEL.md#sourceimage``. The product rule for masters is a
lossless TIFF; ingest also accepts PNG and JPEG. Current ingest accepts
three magics: the 4-byte classic TIFF magic
``II*\\x00`` or ``MM\\x00*`` (media type ``image/tiff``), the 8-byte PNG
signature ``89 50 4E 47 0D 0A 1A 0A`` (media type ``image/png``), and the
3-byte JPEG marker ``FF D8 FF`` (media type ``image/jpeg``). Any other
prefix is rejected, including BigTIFF, GIF, and WebP. This function does
not decode pixels. Lossless compression is enforced by
``prw.lossless_tiff`` when a pixel command reads a TIFF; PNG and JPEG
pixels are decoded by ``prw.pillow_raster``. A checksum mismatch is an
``IntegrityFailure``: a protocol event with a random UUID, the presented
hash, the expected hash, and a UTC timestamp. It is not observed evidence,
it is not a hypothesis, and it has no epistemic class. The presented bytes
are not modified.

This module does not parse an IFD, read header PPI or PNG/JPEG metadata,
create a calibration, or write a project directory. Decoder name and
version are recorded by the pixel command that reads the samples.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from prw.identity import (
    ABSENT,
    URL_NAMESPACE,
    canonical_json,
    hash_value,
    require_hash,
)

TIFF_MEDIA_TYPE: Literal["image/tiff"] = "image/tiff"
PNG_MEDIA_TYPE: Literal["image/png"] = "image/png"
JPEG_MEDIA_TYPE: Literal["image/jpeg"] = "image/jpeg"

MediaType = Literal["image/tiff", "image/png", "image/jpeg"]

_LITTLE_ENDIAN_TIFF = b"II*\x00"
_BIG_ENDIAN_TIFF = b"MM\x00*"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"

# Largest presented file accepted at ingest. The cap runs before the payload
# is copied and hashed, so an oversized input is rejected without a full
# allocation; the pixel decoder applies its own decoded-byte cap.
MAX_INPUT_BYTES = 2_000_000_000


def content_hash_id(content_hash: str) -> uuid.UUID:
    """Return the UUIDv5 of a ``SourceImage`` content hash.

    The id input is that hash alone, as canonical JSON. Byte length and
    media type are stored on a verified record and are not part of the id.
    """
    checked = require_hash(content_hash)
    if checked == ABSENT:
        raise ValueError("A content hash is a sha256: digest.")
    return uuid.uuid5(URL_NAMESPACE, canonical_json(checked))


def ingest_bytes(
    presented: bytes | bytearray,
    *,
    expected_hash: str | None = None,
) -> VerifiedBytes | IntegrityFailure | UnsupportedMediaType:
    """Hash ``presented`` and accept it only when its magic is supported.

    When ``expected_hash`` is supplied and differs, the result is an
    ``IntegrityFailure`` and not a hypothesis. An unrecognized prefix is
    an unsupported media type and not a hypothesis. ``presented`` is left
    unchanged.
    """
    if not isinstance(presented, bytes | bytearray):
        raise TypeError("Ingest reads caller-supplied bytes.")
    if len(presented) > MAX_INPUT_BYTES:
        raise ValueError(
            f"The presented file exceeds the {MAX_INPUT_BYTES}-byte input cap."
        )
    payload = bytes(presented)
    presented_hash = hash_value(payload)
    media_type = sniff_media_type(payload)
    if media_type is None:
        return UnsupportedMediaType(
            presented_hash=presented_hash,
            byte_length=len(payload),
        )
    if expected_hash is not None:
        recorded = require_hash(expected_hash)
        if recorded == ABSENT:
            raise ValueError("An expected hash is a sha256: digest.")
        if recorded != presented_hash:
            return IntegrityFailure(
                id=uuid.uuid4(),
                source_image_id=content_hash_id(recorded),
                presented_hash=presented_hash,
                expected_hash=recorded,
                timestamp=_utc_now(),
            )
    return VerifiedBytes(
        id=content_hash_id(presented_hash),
        content_hash=presented_hash,
        byte_length=len(payload),
        media_type=media_type,
    )


def sniff_media_type(payload: bytes) -> MediaType | None:
    """Return the media type of a recognized magic prefix, or ``None``.

    Classic TIFF keeps the 4-byte magics ``II*\\x00`` and ``MM\\x00*``,
    PNG is the 8-byte signature, and JPEG is the 3-byte ``FF D8 FF``
    marker. Any other prefix, including BigTIFF, GIF, and WebP, returns
    ``None``. The payload is not decoded and no header field is read.
    """
    if payload[:4] in (_LITTLE_ENDIAN_TIFF, _BIG_ENDIAN_TIFF):
        return TIFF_MEDIA_TYPE
    if payload[:8] == _PNG_MAGIC:
        return PNG_MEDIA_TYPE
    if payload[:3] == _JPEG_MAGIC:
        return JPEG_MEDIA_TYPE
    return None


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_utc(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("A timestamp is UTC ISO-8601.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("A timestamp is UTC ISO-8601.")
    return value


@dataclass(frozen=True, slots=True)
class VerifiedBytes:
    """Hash record for accepted image bytes. Start of an observed source.

    Pixel width, pixel height, ``fragment_id``, face, and ``storage_path``
    are absent. Header PPI is not read, and no calibration is created.
    """

    id: uuid.UUID
    content_hash: str
    byte_length: int
    media_type: MediaType

    def __post_init__(self) -> None:
        if self.media_type not in (TIFF_MEDIA_TYPE, PNG_MEDIA_TYPE, JPEG_MEDIA_TYPE):
            raise ValueError("The media type is image/tiff, image/png, or image/jpeg.")
        if self.byte_length < 0:
            raise ValueError("byte_length is the number of presented bytes.")
        if self.id != content_hash_id(self.content_hash):
            raise ValueError("VerifiedBytes.id does not match its content hash.")


@dataclass(frozen=True, slots=True)
class IntegrityFailure:
    """Protocol event for a checksum mismatch.

    Not observed evidence, not a hypothesis, and not an epistemic class.
    The bytes are not repaired.
    """

    id: uuid.UUID
    source_image_id: uuid.UUID
    presented_hash: str
    expected_hash: str
    timestamp: str

    def __post_init__(self) -> None:
        if self.id.version != 4:
            raise ValueError("An IntegrityFailure id is a random UUID.")
        presented = require_hash(self.presented_hash)
        expected = require_hash(self.expected_hash)
        if presented == ABSENT or expected == ABSENT:
            raise ValueError("A checksum comparison uses sha256: digests.")
        if presented == expected:
            raise ValueError("An IntegrityFailure records hashes that differ.")
        if self.source_image_id != content_hash_id(expected):
            raise ValueError(
                "source_image_id is the recorded source the failure qualifies."
            )
        _require_utc(self.timestamp)


@dataclass(frozen=True, slots=True)
class UnsupportedMediaType:
    """Rejected bytes with an unrecognized magic prefix.

    Not a hypothesis, not observed evidence, and not an ``IntegrityFailure``.
    """

    presented_hash: str
    byte_length: int

    def __post_init__(self) -> None:
        checked = require_hash(self.presented_hash)
        if checked == ABSENT:
            raise ValueError("A presented hash is a sha256: digest.")
        if self.byte_length < 0:
            raise ValueError("byte_length is the number of presented bytes.")
