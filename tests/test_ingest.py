"""Synthetic ingest: TIFF, PNG, and JPEG magics, hashes, and mismatches."""

import dataclasses
import io
import uuid
from datetime import datetime, timedelta

import pytest
from PIL import Image

from prw.identity import URL_NAMESPACE, canonical_json, hash_value
from prw.ingest import (
    JPEG_MEDIA_TYPE,
    PNG_MEDIA_TYPE,
    TIFF_MEDIA_TYPE,
    IntegrityFailure,
    UnsupportedMediaType,
    VerifiedBytes,
    content_hash_id,
    ingest_bytes,
    sniff_media_type,
)

_LITTLE = b"II*\x00synthetic"
_BIG = b"MM\x00*synthetic"


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("L", (3, 2), color=128).save(buffer, format="PNG")
    return buffer.getvalue()


def _jpeg_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("L", (3, 2), color=128).save(buffer, format="JPEG")
    return buffer.getvalue()


def _field_names(record: object) -> set[str]:
    return {item.name for item in dataclasses.fields(record)}  # type: ignore[arg-type]


def test_matching_tiff_returns_a_content_hash_record() -> None:
    digest = hash_value(_LITTLE)
    verified = ingest_bytes(_LITTLE, expected_hash=digest)
    repeated = ingest_bytes(_BIG)
    assert isinstance(verified, VerifiedBytes)
    assert isinstance(repeated, VerifiedBytes)
    assert verified.content_hash == digest
    assert verified.byte_length == len(_LITTLE)
    assert verified.media_type == TIFF_MEDIA_TYPE
    assert verified.id == content_hash_id(digest)
    assert verified.id == uuid.uuid5(URL_NAMESPACE, canonical_json(digest))
    assert verified.id.version == 5
    absent = {
        "pixel_width",
        "pixel_height",
        "fragment_id",
        "face",
        "storage_path",
        "claimed_resolution_ppi",
        "epistemic_class",
    }
    assert _field_names(verified).isdisjoint(absent)
    assert repeated.media_type == TIFF_MEDIA_TYPE


def test_checksum_mismatch_is_an_integrity_failure_and_not_a_hypothesis() -> None:
    presented = bytearray(_LITTLE)
    snapshot = bytes(presented)
    expected = hash_value(_BIG)
    failure = ingest_bytes(presented, expected_hash=expected)
    assert bytes(presented) == snapshot
    assert isinstance(failure, IntegrityFailure)
    assert failure.presented_hash == hash_value(snapshot)
    assert failure.expected_hash == expected
    assert failure.source_image_id == content_hash_id(expected)
    assert failure.id.version == 4
    parsed = datetime.fromisoformat(failure.timestamp)
    assert parsed.utcoffset() == timedelta(0)
    names = _field_names(failure)
    assert "epistemic_class" not in names
    assert names.isdisjoint({"hypothesis", "pixel_width", "claimed_resolution_ppi"})


def test_png_and_jpeg_magics_are_accepted_with_their_media_type() -> None:
    png = _png_bytes()
    verified_png = ingest_bytes(png, expected_hash=hash_value(png))
    assert isinstance(verified_png, VerifiedBytes)
    assert verified_png.media_type == PNG_MEDIA_TYPE == "image/png"
    assert verified_png.content_hash == hash_value(png)
    assert verified_png.byte_length == len(png)
    assert verified_png.id == content_hash_id(hash_value(png))

    jpeg = _jpeg_bytes()
    verified_jpeg = ingest_bytes(jpeg)
    assert isinstance(verified_jpeg, VerifiedBytes)
    assert verified_jpeg.media_type == JPEG_MEDIA_TYPE == "image/jpeg"
    assert verified_jpeg.content_hash == hash_value(jpeg)

    # Ingest hashes and sniffs; it does not decode pixels. A payload that
    # is only the PNG signature is accepted as image/png all the same.
    signature_only = ingest_bytes(b"\x89PNG\r\n\x1a\n")
    assert isinstance(signature_only, VerifiedBytes)
    assert signature_only.media_type == "image/png"

    # TIFF inputs keep the exact record they had before PNG/JPEG support.
    tiff = ingest_bytes(_LITTLE)
    assert isinstance(tiff, VerifiedBytes)
    assert tiff.media_type == TIFF_MEDIA_TYPE == "image/tiff"


def test_sniff_media_type_names_the_three_magics_and_nothing_else() -> None:
    assert sniff_media_type(_LITTLE) == "image/tiff"
    assert sniff_media_type(_BIG) == "image/tiff"
    assert sniff_media_type(_png_bytes()) == "image/png"
    assert sniff_media_type(_jpeg_bytes()) == "image/jpeg"
    assert sniff_media_type(b"") is None
    assert sniff_media_type(b"II*") is None
    assert sniff_media_type(b"\x89PNG\r\n\x1a") is None
    assert sniff_media_type(b"\xff\xd8") is None
    assert sniff_media_type(b"GIF89a") is None


def test_unknown_magic_bytes_are_an_unsupported_media_type() -> None:
    cases = {
        "random": b"not-an-image-at-all",
        "gif87": b"GIF87a" + b"\x00" * 16,
        "gif89": b"GIF89a" + b"\x00" * 16,
        "webp": b"RIFF" + b"\x24\x00\x00\x00" + b"WEBP" + b"\x00" * 16,
        "bigtiff": b"II+\x00" + b"\x00" * 16,
        "short": b"II*",
    }
    for name, payload in cases.items():
        rejected = ingest_bytes(payload, expected_hash=hash_value(payload))
        assert isinstance(rejected, UnsupportedMediaType), name
        assert not isinstance(rejected, VerifiedBytes | IntegrityFailure), name
        assert rejected.presented_hash == hash_value(payload), name
        assert rejected.byte_length == len(payload), name
        assert "epistemic_class" not in _field_names(rejected), name


def test_a_png_with_a_wrong_expected_hash_is_an_integrity_failure() -> None:
    png = _png_bytes()
    expected = hash_value(_LITTLE)
    failure = ingest_bytes(png, expected_hash=expected)
    assert isinstance(failure, IntegrityFailure)
    assert not isinstance(failure, VerifiedBytes)
    assert failure.presented_hash == hash_value(png)
    assert failure.expected_hash == expected
    assert failure.source_image_id == content_hash_id(expected)
    assert failure.id.version == 4
    parsed = datetime.fromisoformat(failure.timestamp)
    assert parsed.utcoffset() == timedelta(0)


def test_verified_bytes_refuses_a_media_type_outside_the_three() -> None:
    digest = hash_value(_LITTLE)
    with pytest.raises(ValueError, match="image/tiff, image/png, or image/jpeg"):
        VerifiedBytes(
            id=content_hash_id(digest),
            content_hash=digest,
            byte_length=len(_LITTLE),
            media_type="image/gif",  # type: ignore[arg-type]
        )
