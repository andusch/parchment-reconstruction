"""The only module that fetches weights. It imports ``urllib`` for that GET.

The GET is one user-initiated HTTPS request of the pinned file. Nothing in
this module runs at import time. CI and tests do not call the pinned URL.
A test injects a loopback target through ``pin``. The host allow-list is
not widened to follow a redirect. A mismatch, a short body, an off-list
redirect, or an interrupted read leaves no cache file.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from typing import IO

from prw.model_cache import (
    PINNED_MODEL,
    HashedFile,
    ModelPin,
    cache_status,
    discard,
    fetch_envelope,
    hash_file,
    open_part,
    publish_verified,
    write_sidecar,
)
from prw.provenance import ProvenanceEnvelope


@dataclass(frozen=True, slots=True)
class ModelFetch:
    """One completed fetch. ``already_cached`` means no GET was made."""

    path: Path
    already_cached: bool
    byte_length: int
    sha256: str
    md5: str
    envelope: ProvenanceEnvelope


class _AllowListRedirect(urllib.request.HTTPRedirectHandler):
    """Stop when a redirect leaves the injected allow-list."""

    def __init__(self, allow_hosts: frozenset[str]) -> None:
        super().__init__()
        self._allow_hosts = allow_hosts

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        _require_fetch_url(newurl, self._allow_hosts, redirect=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_model(
    cache: Path,
    *,
    code_version: str,
    pin: ModelPin = PINNED_MODEL,
) -> ModelFetch:
    """Fetch ``pin`` into ``cache`` when the operator asked. Return the file.

    A file already in ``cache`` whose SHA-256 and MD5 match ``pin`` is kept.
    That path does not open a connection.
    """
    if code_version == "":
        raise ValueError("code_version is required.")
    status = cache_status(cache, pin=pin)
    if status.pinned and status.byte_length is not None:
        hashed = hash_file(status.path)
        envelope = fetch_envelope(pin, hashed=hashed, code_version=code_version)
        write_sidecar(cache, pin, hashed, envelope)
        os.chmod(status.path, 0o444)
        return ModelFetch(
            path=status.path,
            already_cached=True,
            byte_length=hashed.byte_length,
            sha256=hashed.sha256,
            md5=hashed.md5_hex,
            envelope=envelope,
        )
    allow = frozenset(host.lower() for host in pin.allow_hosts)
    _require_fetch_url(pin.url, allow, redirect=False)
    cache.mkdir(parents=True, exist_ok=True)
    part = cache / f"{pin.filename}.part"
    try:
        hashed, content_length = _download(pin, part, allow)
    except ValueError:
        discard(part)
        raise
    try:
        envelope = publish_verified(
            cache,
            part=part,
            hashed=hashed,
            pin=pin,
            code_version=code_version,
            content_length=content_length,
        )
    except ValueError:
        discard(part)
        raise
    path = cache / pin.filename
    return ModelFetch(
        path=path,
        already_cached=False,
        byte_length=hashed.byte_length,
        sha256=hashed.sha256,
        md5=hashed.md5_hex,
        envelope=envelope,
    )


def _download(
    pin: ModelPin,
    part: Path,
    allow: frozenset[str],
) -> tuple[HashedFile, int | None]:
    opener = urllib.request.build_opener(_AllowListRedirect(allow))
    request = urllib.request.Request(pin.url, method="GET")
    sha256 = hashlib.sha256()
    md5 = hashlib.md5()
    length = 0
    content_length: int | None = None
    try:
        with opener.open(request, timeout=pin.timeout_seconds) as response:
            _require_fetch_url(response.geturl(), allow, redirect=True)
            status = response.status
            if status != 200:
                raise ValueError("The fetch requires HTTP 200.")
            content_length = _content_length(response.headers.get("Content-Length"))
            if content_length is not None and content_length > pin.maximum_bytes:
                raise ValueError("The download is longer than the maximum.")
            fd = open_part(part)
            try:
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    length += len(chunk)
                    if length > pin.maximum_bytes:
                        raise ValueError("The download is longer than the maximum.")
                    sha256.update(chunk)
                    md5.update(chunk)
                    os.write(fd, chunk)
            finally:
                os.close(fd)
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        http.client.HTTPException,
    ) as exc:
        raise ValueError("The fetch did not complete.") from exc
    return (
        HashedFile(
            sha256_hex=sha256.hexdigest(),
            md5_hex=md5.hexdigest(),
            byte_length=length,
        ),
        content_length,
    )


def _content_length(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError("Content-Length is an integer.") from exc
    if parsed < 0:
        raise ValueError("Content-Length is an integer.")
    return parsed


def _require_fetch_url(url: str, allow: frozenset[str], *, redirect: bool) -> None:
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname
    if host is None or parsed.username is not None or parsed.password is not None:
        raise ValueError(
            "The fetch URL names an allow-listed host and has no user info."
        )
    lowered = host.lower()
    if lowered not in allow:
        if redirect:
            raise ValueError(f"A redirect to {lowered} is off the allow-list.")
        raise ValueError(f"The fetch host {lowered} is off the allow-list.")
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and _loopback(lowered):
        return
    raise ValueError("The fetch is HTTPS.")


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False
