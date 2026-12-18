"""Loopback stand-in for the pinned weight fetch. The pinned URL is not called."""

from __future__ import annotations

import ast
import hashlib
import json
import stat
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from prw.model_cache import PINNED_SHA256, ModelPin
from prw.model_fetch import fetch_model

ROOT = Path(__file__).resolve().parents[1]
_NETWORK = frozenset({"urllib", "http", "socket", "ssl"})


class _Loopback:
    def __init__(self, handler: type[BaseHTTPRequestHandler]) -> None:
        self.httpd = HTTPServer(("127.0.0.1", 0), handler)
        self.port = int(self.httpd.server_address[1])
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def _handler(
    *,
    body: bytes,
    content_length: int | None,
    location: str | None,
    hits: list[int],
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(1)
            if location is not None:
                self.send_response(302)
                self.send_header("Location", location)
                self.end_headers()
                return
            self.send_response(200)
            length = len(body) if content_length is None else content_length
            self.send_header("Content-Length", str(length))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    return Handler


@pytest.fixture
def loopback() -> Iterator[object]:
    started: list[_Loopback] = []

    def start(handler: type[BaseHTTPRequestHandler]) -> _Loopback:
        server = _Loopback(handler)
        started.append(server)
        return server

    yield start
    for server in started:
        server.close()


def _pin(url: str, body: bytes, *, maximum_bytes: int = 1024) -> ModelPin:
    return ModelPin(
        url=url,
        filename="medium.safetensors",
        sha256_hex=hashlib.sha256(body).hexdigest(),
        md5_hex=hashlib.md5(body).hexdigest(),
        allow_hosts=("127.0.0.1",),
        zenodo_record="21788410",
        license="Apache-2.0",
        stated_size="63.8 MB",
        maximum_bytes=maximum_bytes,
        timeout_seconds=5,
    )


def _usable(cache: Path) -> list[Path]:
    if not cache.exists():
        return []
    return [
        path
        for path in cache.iterdir()
        if path.name in {"medium.safetensors", "medium.safetensors.part"}
    ]


def test_only_model_fetch_imports_the_network_stack() -> None:
    offenders: list[str] = []
    fetch_imports: set[str] = set()
    for path in (ROOT / "src" / "prw").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(
                    alias.name.split(".", maxsplit=1)[0] for alias in node.names
                )
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                found.add(node.module.split(".", maxsplit=1)[0])
        hits = found & _NETWORK
        rel = path.relative_to(ROOT / "src" / "prw").as_posix()
        if rel == "model_fetch.py":
            fetch_imports = hits
        elif hits:
            offenders.append(rel)
    assert offenders == []
    assert "urllib" in fetch_imports
    assert "http" in fetch_imports


def test_a_matching_loopback_file_is_published_read_only(
    tmp_path: Path, loopback: object
) -> None:
    body = b"synthetic-weights"
    hits: list[int] = []
    server = loopback(  # type: ignore[operator]
        _handler(body=body, content_length=None, location=None, hits=hits)
    )
    pin = _pin(f"http://127.0.0.1:{server.port}/medium.safetensors", body)
    cache = tmp_path / "cache"
    result = fetch_model(cache, code_version="abc123", pin=pin)
    assert result.already_cached is False
    assert result.sha256 == "sha256:" + hashlib.sha256(body).hexdigest()
    assert result.md5 == hashlib.md5(body).hexdigest()
    assert result.envelope.model_hash == result.sha256
    assert result.envelope.source_hashes == (result.sha256,)
    assert result.envelope.algorithm_name == "pinned_model_fetch"
    assert result.envelope.algorithm_version == "1"
    assert result.envelope.random_seed is None
    assert "random_seed" not in result.envelope.content_mapping()
    assert result.envelope.decoder_name == "absent"
    blob = json.loads(result.envelope.parameter_blob)
    assert blob["url"] == pin.url
    assert blob["md5"] == pin.md5_hex
    assert blob["sha256"] == result.sha256
    assert blob["license"] == "Apache-2.0"
    assert blob["zenodo_record"] == "21788410"
    assert blob["filename"] == "medium.safetensors"
    weight = cache / "medium.safetensors"
    assert weight.read_bytes() == body
    assert stat.S_IMODE(weight.stat().st_mode) & 0o222 == 0
    sidecar = json.loads((cache / "fetch.json").read_text(encoding="utf-8"))
    assert sidecar["record"] == "ModelFetch"
    assert sidecar["label"] == "pinned model"
    assert "epistemic_class" not in sidecar
    assert "random_seed" not in sidecar["envelope"]
    assert hits == [1]
    again = fetch_model(cache, code_version="abc123", pin=pin)
    assert again.already_cached is True
    assert hits == [1]


def test_a_wrong_hash_leaves_no_usable_file(tmp_path: Path, loopback: object) -> None:
    body = b"wrong-bytes"
    hits: list[int] = []
    server = loopback(  # type: ignore[operator]
        _handler(body=body, content_length=None, location=None, hits=hits)
    )
    pin = _pin(f"http://127.0.0.1:{server.port}/medium.safetensors", b"other")
    cache = tmp_path / "cache"
    with pytest.raises(ValueError, match="pinned SHA-256"):
        fetch_model(cache, code_version="abc123", pin=pin)
    assert _usable(cache) == []


def test_a_short_file_leaves_no_usable_file(tmp_path: Path, loopback: object) -> None:
    body = b"short"
    hits: list[int] = []
    server = loopback(  # type: ignore[operator]
        _handler(body=body, content_length=100, location=None, hits=hits)
    )
    pin = _pin(f"http://127.0.0.1:{server.port}/medium.safetensors", body)
    cache = tmp_path / "cache"
    with pytest.raises(ValueError, match=r"short|did not complete"):
        fetch_model(cache, code_version="abc123", pin=pin)
    assert _usable(cache) == []


def test_an_off_list_redirect_leaves_no_usable_file(
    tmp_path: Path, loopback: object
) -> None:
    body = b"elsewhere"
    first_hits: list[int] = []
    second_hits: list[int] = []
    denied = loopback(  # type: ignore[operator]
        _handler(body=body, content_length=None, location=None, hits=second_hits)
    )
    server = loopback(  # type: ignore[operator]
        _handler(
            body=b"",
            content_length=None,
            location=f"http://localhost:{denied.port}/medium.safetensors",
            hits=first_hits,
        )
    )
    pin = ModelPin(
        url=f"http://127.0.0.1:{server.port}/medium.safetensors",
        filename="medium.safetensors",
        sha256_hex=hashlib.sha256(body).hexdigest(),
        md5_hex=hashlib.md5(body).hexdigest(),
        allow_hosts=("127.0.0.1",),
        zenodo_record="21788410",
        license="Apache-2.0",
        stated_size="63.8 MB",
        maximum_bytes=1024,
        timeout_seconds=5,
    )
    cache = tmp_path / "cache"
    with pytest.raises(ValueError, match="off the allow-list"):
        fetch_model(cache, code_version="abc123", pin=pin)
    assert _usable(cache) == []
    assert first_hits == [1]
    assert second_hits == []


def test_an_interrupted_download_leaves_no_usable_file(
    tmp_path: Path, loopback: object
) -> None:
    hits: list[int] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(1)
            self.send_response(200)
            self.send_header("Content-Length", "40")
            self.end_headers()
            self.wfile.write(b"partial")
            self.connection.close()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = loopback(Handler)  # type: ignore[operator]
    pin = _pin(f"http://127.0.0.1:{server.port}/medium.safetensors", b"partial")
    cache = tmp_path / "cache"
    with pytest.raises(ValueError, match=r"short|did not complete"):
        fetch_model(cache, code_version="abc123", pin=pin)
    assert _usable(cache) == []


def test_the_pinned_url_is_not_fetched(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    with pytest.raises(RuntimeError, match=r"Network access denied.*zenodo\.org"):
        fetch_model(cache, code_version="abc123")
    assert _usable(cache) == []
    assert PINNED_SHA256 == (
        "15313b51ace64cbfa81f8f6ef25ad64f04e5a6fb7f7823e67b107527bc081ac9"
    )


def test_http_to_a_non_loopback_host_is_refused_before_a_connection(
    tmp_path: Path,
) -> None:
    pin = ModelPin(
        url="http://example.com/medium.safetensors",
        filename="medium.safetensors",
        sha256_hex="ab" * 32,
        md5_hex="cd" * 16,
        allow_hosts=("example.com",),
        zenodo_record="21788410",
        license="Apache-2.0",
        stated_size="63.8 MB",
        maximum_bytes=1024,
        timeout_seconds=5,
    )
    with pytest.raises(ValueError, match="HTTPS"):
        fetch_model(tmp_path / "cache", code_version="abc123", pin=pin)
    assert _usable(tmp_path / "cache") == []
