"""Pinned PP-OCRv6 medium cache. This module does not open a network connection.

The pin is the file Andu fetched from Zenodo record 21788410 and confirmed
on 2026-12-18. The SHA-256 is the provenance ``model_hash``. The Zenodo MD5
is a second check and is not that hash. A file with another digest is not
the pinned model. Weights stay outside the checkout.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prw.identity import ABSENT, canonical_json, nofollow_flag, write_new_file
from prw.provenance import ProvenanceEnvelope
from prw.syncroot import Platform

ALGORITHM_NAME = "pinned_model_fetch"
ALGORITHM_VERSION = "1"
FILENAME = "medium.safetensors"
PINNED_URL = "https://zenodo.org/records/21788410/files/medium.safetensors?download=1"
PINNED_SHA256 = "15313b51ace64cbfa81f8f6ef25ad64f04e5a6fb7f7823e67b107527bc081ac9"
PINNED_MD5 = "e3411a453ce3b9e9efae3f8631d85762"
PINNED_HOSTS = ("zenodo.org",)
ZENODO_RECORD = "21788410"
LICENSE = "Apache-2.0"
STATED_SIZE = "63.8 MB"
MAXIMUM_BYTES = 70 * 1024 * 1024
TIMEOUT_SECONDS = 120
LABEL_ABSENT = "absent"
LABEL_PINNED = "pinned model"
LABEL_NOT_PINNED = "not the pinned model"
_READ_ONLY = 0o444
_PART_MODE = 0o600


@dataclass(frozen=True, slots=True)
class ModelPin:
    """One pinned weight file. Tests inject a stand-in. The CLI does not."""

    url: str
    filename: str
    sha256_hex: str
    md5_hex: str
    allow_hosts: tuple[str, ...]
    zenodo_record: str
    license: str
    stated_size: str
    maximum_bytes: int
    timeout_seconds: int

    def __post_init__(self) -> None:
        if self.filename != Path(self.filename).name or self.filename in {
            "",
            ".",
            "..",
        }:
            raise ValueError("The pinned filename is a single path segment.")
        if len(self.sha256_hex) != 64 or any(
            char not in "0123456789abcdef" for char in self.sha256_hex
        ):
            raise ValueError("The pinned SHA-256 is 64 lowercase hex digits.")
        if len(self.md5_hex) != 32 or any(
            char not in "0123456789abcdef" for char in self.md5_hex
        ):
            raise ValueError("The pinned MD5 is 32 lowercase hex digits.")
        if self.maximum_bytes < 1:
            raise ValueError("The maximum byte length is positive.")
        if not self.allow_hosts:
            raise ValueError("The host allow-list names at least one host.")


PINNED_MODEL = ModelPin(
    url=PINNED_URL,
    filename=FILENAME,
    sha256_hex=PINNED_SHA256,
    md5_hex=PINNED_MD5,
    allow_hosts=PINNED_HOSTS,
    zenodo_record=ZENODO_RECORD,
    license=LICENSE,
    stated_size=STATED_SIZE,
    maximum_bytes=MAXIMUM_BYTES,
    timeout_seconds=TIMEOUT_SECONDS,
)


@dataclass(frozen=True, slots=True)
class HashedFile:
    """Digests of one local file. ``sha256`` carries the ``sha256:`` prefix."""

    sha256_hex: str
    md5_hex: str
    byte_length: int

    @property
    def sha256(self) -> str:
        return "sha256:" + self.sha256_hex


@dataclass(frozen=True, slots=True)
class ModelCacheStatus:
    """What the cache directory holds. A fetch is not implied."""

    cache: Path
    path: Path
    present: bool
    pinned: bool
    label: str
    sha256: str
    md5: str
    byte_length: int | None


def default_cache_dir(
    *,
    home: Path,
    env: Mapping[str, str],
    platform: Platform,
) -> Path:
    """Return the platform user-data directory for the weight cache."""
    if platform == "linux":
        configured = env.get("XDG_DATA_HOME", "")
        base = Path(configured) if configured else home / ".local" / "share"
        return base / "parchment-workbench" / "models"
    if platform == "darwin":
        return (
            home / "Library" / "Application Support" / "parchment-workbench" / "models"
        )
    if platform == "win32":
        configured = env.get("LOCALAPPDATA", "")
        if configured == "":
            raise ValueError("LOCALAPPDATA is required on Windows.")
        return Path(configured) / "parchment-workbench" / "models"
    raise ValueError("The platform is darwin, win32, or linux.")


def resolve_cache_dir(
    cache: Path | None,
    *,
    home: Path,
    env: Mapping[str, str],
    platform: Platform,
) -> Path:
    """Return ``cache``, else ``PRW_MODEL_CACHE``, else the platform default."""
    if cache is not None:
        return cache
    configured = env.get("PRW_MODEL_CACHE", "")
    if configured != "":
        return Path(configured)
    return default_cache_dir(home=home, env=env, platform=platform)


def cache_status(cache: Path, *, pin: ModelPin = PINNED_MODEL) -> ModelCacheStatus:
    """Hash the cache file when it is a regular file. Do not follow a symlink."""
    path = cache / pin.filename
    if path.is_symlink() or not path.is_file():
        return ModelCacheStatus(
            cache=cache,
            path=path,
            present=False,
            pinned=False,
            label=LABEL_ABSENT,
            sha256=ABSENT,
            md5=ABSENT,
            byte_length=None,
        )
    hashed = hash_file(path)
    pinned = hashed.sha256_hex == pin.sha256_hex and hashed.md5_hex == pin.md5_hex
    return ModelCacheStatus(
        cache=cache,
        path=path,
        present=True,
        pinned=pinned,
        label=LABEL_PINNED if pinned else LABEL_NOT_PINNED,
        sha256=hashed.sha256,
        md5=hashed.md5_hex,
        byte_length=hashed.byte_length,
    )


def hash_file(path: Path) -> HashedFile:
    """Return the SHA-256 and MD5 of a regular file. Do not follow a symlink."""
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path.name} is not a regular file.")
    sha256 = hashlib.sha256()
    md5 = hashlib.md5()
    length = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(64 * 1024)
            if not chunk:
                break
            sha256.update(chunk)
            md5.update(chunk)
            length += len(chunk)
    return HashedFile(
        sha256_hex=sha256.hexdigest(),
        md5_hex=md5.hexdigest(),
        byte_length=length,
    )


def digests_match(hashed: HashedFile, pin: ModelPin) -> bool:
    """Return whether ``hashed`` is the pinned file."""
    return hashed.sha256_hex == pin.sha256_hex and hashed.md5_hex == pin.md5_hex


def open_part(path: Path) -> int:
    """Create a new part file. A symlink is refused and is not followed."""
    if path.is_symlink():
        raise ValueError(f"{path.name} is a symlink.")
    if path.exists():
        path.unlink()
    try:
        return os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow_flag(),
            _PART_MODE,
        )
    except OSError as exc:
        raise ValueError(f"cannot create {path.name}: {exc.strerror}") from exc


def discard(path: Path) -> None:
    """Remove a regular part file. Leave a symlink in place and unlinked from use."""
    if path.is_symlink() or not path.is_file():
        return
    path.unlink()


def publish_verified(
    cache: Path,
    *,
    part: Path,
    hashed: HashedFile,
    pin: ModelPin,
    code_version: str,
    content_length: int | None,
) -> ProvenanceEnvelope:
    """Refuse a mismatch, then publish a read-only file and a provenance sidecar.

    ``content_length`` is the response length when the server sent one. A
    short body is refused before the part file becomes the cache file.
    """
    if content_length is not None and hashed.byte_length != content_length:
        discard(part)
        raise ValueError("The download is short.")
    if hashed.byte_length > pin.maximum_bytes:
        discard(part)
        raise ValueError("The download is longer than the maximum.")
    if not digests_match(hashed, pin):
        discard(part)
        raise ValueError("The download does not match the pinned SHA-256 and MD5.")
    envelope = fetch_envelope(pin, hashed=hashed, code_version=code_version)
    weight = cache / pin.filename
    sidecar_part = cache / "fetch.json.part"
    sidecar = cache / "fetch.json"
    discard(sidecar_part)
    write_new_file(sidecar_part, sidecar_bytes(envelope, pin, hashed))
    os.replace(part, weight)
    os.replace(sidecar_part, sidecar)
    os.chmod(weight, _READ_ONLY)
    if stat.S_IMODE(weight.stat().st_mode) & 0o222:
        raise ValueError("The cache file is not read-only.")
    return envelope


def fetch_envelope(
    pin: ModelPin,
    *,
    hashed: HashedFile,
    code_version: str,
) -> ProvenanceEnvelope:
    """Build the deterministic provenance envelope for one verified file."""
    parameters: dict[str, Any] = {
        "filename": pin.filename,
        "host_allow_list": list(pin.allow_hosts),
        "license": pin.license,
        "maximum_bytes": pin.maximum_bytes,
        "md5": pin.md5_hex,
        "sha256": "sha256:" + pin.sha256_hex,
        "stated_size": pin.stated_size,
        "timeout_seconds": pin.timeout_seconds,
        "url": pin.url,
        "zenodo_record": pin.zenodo_record,
    }
    return ProvenanceEnvelope.create(
        source_hashes=(hashed.sha256,),
        parameters=parameters,
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=ABSENT,
        decoder_version=ABSENT,
        model_hash=hashed.sha256,
    )


def write_sidecar(
    cache: Path,
    pin: ModelPin,
    hashed: HashedFile,
    envelope: ProvenanceEnvelope,
) -> None:
    """Write ``fetch.json`` beside the weight file."""
    cache.mkdir(parents=True, exist_ok=True)
    part = cache / "fetch.json.part"
    discard(part)
    write_new_file(part, sidecar_bytes(envelope, pin, hashed))
    os.replace(part, cache / "fetch.json")


def sidecar_bytes(
    envelope: ProvenanceEnvelope,
    pin: ModelPin,
    hashed: HashedFile,
) -> bytes:
    """Return the canonical sidecar. A fetch has no epistemic class."""
    payload = {
        "byte_length": hashed.byte_length,
        "envelope": {
            **envelope.content_mapping(),
            "id": str(envelope.id),
        },
        "filename": pin.filename,
        "label": LABEL_PINNED,
        "license": pin.license,
        "md5": hashed.md5_hex,
        "record": "ModelFetch",
        "stated_size": pin.stated_size,
        "url": pin.url,
        "zenodo_record": pin.zenodo_record,
    }
    return canonical_json(payload).encode("utf-8")
