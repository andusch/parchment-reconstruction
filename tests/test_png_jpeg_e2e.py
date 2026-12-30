"""End-to-end PNG and JPEG path through the real CLI entry point.

All fixtures are synthetic, generated with Pillow and numpy under
tmp_path. Tests run through ``python -m prw.cli``. No read of ``data/``,
``scans/``, ``real_data/``, or model weights. Every result is a
synthetic-fixture result; no real-manuscript accuracy is claimed.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

_SYNC_NAMES = (
    "PRW_SYNC_ROOTS",
    "OneDrive",
    "OneDriveConsumer",
    "OneDriveCommercial",
)


def _env(home: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["LOCALAPPDATA"] = str(home / "AppData" / "Local")
    for name in _SYNC_NAMES:
        env.pop(name, None)
    return env


def _run(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "prw.cli", *args],
        capture_output=True,
        text=True,
        check=False,
        env=_env(home),
    )


def _write_rgba_png(path: Path, size: int, square: int, value: int = 230) -> None:
    """One bright opaque square on a fully transparent background."""
    array = np.zeros((size, size, 4), dtype=np.uint8)
    start = (size - square) // 2
    array[start : start + square, start : start + square] = (
        value,
        value,
        value,
        255,
    )
    Image.fromarray(array, "RGBA").save(path, "PNG")


def _write_gray_jpeg(path: Path, size: int, square: int, value: int = 230) -> None:
    """One bright square on a black background, saved as a grayscale JPEG."""
    array = np.zeros((size, size), dtype=np.uint8)
    start = (size - square) // 2
    array[start : start + square, start : start + square] = value
    Image.fromarray(array, "L").save(path, "JPEG", quality=95)


def _source_rows(bundle: Path) -> list[dict[str, object]]:
    text = (bundle / "records" / "source_image.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line]


def test_png_pool_runs_verify_segment_rank_decide_assemble_export(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    images = tmp_path / "images"
    images.mkdir()
    specs = (("piece-a", 240, 140), ("piece-b", 260, 150), ("piece-c", 220, 120))
    fragments = []
    for name, size, square in specs:
        path = images / f"{name}.png"
        _write_rgba_png(path, size, square)
        fragments.append((name, path, size))

    for _name, path, _size in fragments:
        verified = _run(home, "verify", str(path))
        assert verified.returncode == 0, verified.stderr
        payload = json.loads(verified.stdout)
        assert payload["record"] == "VerifiedBytes"
        assert payload["media_type"] == "image/png"

    segmented = _run(
        home,
        "segment",
        str(fragments[0][1]),
        "--label",
        "piece-a",
        "--foreground-threshold",
        "100",
        "--code-version",
        "test-code",
    )
    assert segmented.returncode == 0, segmented.stderr
    outline = json.loads(segmented.stdout)
    assert outline["record"] == "FragmentOutlineRevision"
    assert outline["epistemic_class"] == "interpretation"
    assert outline["producer"] == "machine"
    assert len(outline["polygon"]) >= 4
    assert outline["envelope"]["decoder_name"] == "pillow"
    assert outline["envelope"]["algorithm_name"] == "fragment_outline"
    assert outline["envelope"]["algorithm_version"] == "2"

    edged = _run(
        home,
        "edge",
        str(fragments[0][1]),
        "--label",
        "piece-a",
        "--foreground-threshold",
        "100",
        "--code-version",
        "test-code",
        "--pixels-per-mm",
        "10",
        "--uncertainty",
        "0.1",
    )
    assert edged.returncode == 0, edged.stderr
    assert json.loads(edged.stdout)["record"] == "ChordEdges"

    project = tmp_path / "project"
    initialized = _run(home, "project", "init", str(project))
    assert initialized.returncode == 0, initialized.stderr
    assert json.loads(initialized.stdout)["schema_version"] == 4

    rank_args = ["rank"]
    for name, path, _size in fragments:
        rank_args += ["--image", name, str(path)]
    rank_args += [
        "--foreground-threshold",
        "100",
        "--code-version",
        "test-code",
        "--pixels-per-mm",
        "10",
        "--uncertainty",
        "0.1",
        "--minimum-edge-length-mm",
        "6",
        "--max-candidates-per-pair",
        "4",
        "--project",
        str(project),
        "--decision",
        "1=defer",
    ]
    ranked = _run(home, *rank_args)
    assert ranked.returncode == 0, ranked.stderr
    order = json.loads(ranked.stdout)
    assert order["record"] == "physical_join_order"
    assert order["hypothesis_count"] >= 1

    info = _run(home, "project", "info", str(project), "--decisions")
    assert info.returncode == 0, info.stderr
    info_payload = json.loads(info.stdout)
    assert info_payload["record"] == "ProjectInfo"
    assert info_payload["schema_version"] == 4
    assert len(info_payload["join_ids"]) >= 1
    assert len(info_payload["decisions"]) == 1
    assert info_payload["decisions"][0]["decision"] == "defer"

    decided = _run(
        home,
        "decide",
        "--project",
        str(project),
        "--target",
        info_payload["join_ids"][0],
        "--decision",
        "accept",
    )
    assert decided.returncode == 0, decided.stderr
    decision = json.loads(decided.stdout)
    assert decision["record"] == "ValidationDecision"
    assert decision["decision"] == "accept"

    assembled = _run(
        home,
        "assemble",
        "--project",
        str(project),
        "--code-version",
        "test-code",
        "--n",
        "2",
        "--translation-tolerance-mm",
        "1",
        "--rotation-tolerance-radians",
        "1",
        "--min-width-mm",
        "0",
        "--max-width-mm",
        "1000",
        "--min-height-mm",
        "0",
        "--max-height-mm",
        "1000",
    )
    assert assembled.returncode == 0, assembled.stderr
    search = json.loads(assembled.stdout)
    assert search["record"] == "AssemblySearch"
    assert len(search["assemblies"]) >= 1

    bundle = tmp_path / "bundle"
    exported = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(bundle),
        "--type",
        "audit",
    )
    assert exported.returncode == 0, exported.stderr
    export_payload = json.loads(exported.stdout)
    assert export_payload["record"] == "Export"
    assert export_payload["written"] is True
    assert export_payload["schema_version"] == 4

    rows = _source_rows(bundle)
    assert len(rows) == 3
    by_width = {row["pixel_width"]: row for row in rows}
    for _name, _path, size in fragments:
        row = by_width[size]
        assert row["media_type"] == "image/png"
        assert row["pixel_height"] == size
        assert row["color_space"] == "RGBAlpha"
    assert len(list((bundle / "sources").iterdir())) == 3

    verified_bundle = _run(home, "export-verify", str(bundle))
    assert verified_bundle.returncode == 0, verified_bundle.stderr
    verify_payload = json.loads(verified_bundle.stdout)
    assert verify_payload["record"] == "ExportVerify"
    assert verify_payload["ok"] is True
    assert verify_payload["problems"] == []

    checked = _run(home, "project", "verify", str(project))
    assert checked.returncode == 0, checked.stderr
    assert json.loads(checked.stdout)["ok"] is True


def test_jpeg_pool_runs_verify_segment_rank_export(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    images = tmp_path / "images"
    images.mkdir()
    specs = (("piece-a", 240, 140), ("piece-b", 260, 150))
    fragments = []
    for name, size, square in specs:
        path = images / f"{name}.jpg"
        _write_gray_jpeg(path, size, square)
        fragments.append((name, path, size))

    for _name, path, _size in fragments:
        verified = _run(home, "verify", str(path))
        assert verified.returncode == 0, verified.stderr
        payload = json.loads(verified.stdout)
        assert payload["record"] == "VerifiedBytes"
        assert payload["media_type"] == "image/jpeg"

    segmented = _run(
        home,
        "segment",
        str(fragments[0][1]),
        "--label",
        "piece-a",
        "--foreground-threshold",
        "100",
        "--code-version",
        "test-code",
    )
    assert segmented.returncode == 0, segmented.stderr
    outline = json.loads(segmented.stdout)
    assert outline["record"] == "FragmentOutlineRevision"
    assert outline["envelope"]["decoder_name"] == "pillow"

    project = tmp_path / "project"
    initialized = _run(home, "project", "init", str(project))
    assert initialized.returncode == 0, initialized.stderr

    rank_args = ["rank"]
    for name, path, _size in fragments:
        rank_args += ["--image", name, str(path)]
    rank_args += [
        "--foreground-threshold",
        "100",
        "--code-version",
        "test-code",
        "--pixels-per-mm",
        "10",
        "--uncertainty",
        "0.1",
        "--minimum-edge-length-mm",
        "6",
        "--project",
        str(project),
    ]
    ranked = _run(home, *rank_args)
    assert ranked.returncode == 0, ranked.stderr
    order = json.loads(ranked.stdout)
    assert order["record"] == "physical_join_order"
    assert order["hypothesis_count"] >= 1

    bundle = tmp_path / "bundle"
    exported = _run(home, "export", "--project", str(project), "--out", str(bundle))
    assert exported.returncode == 0, exported.stderr
    assert json.loads(exported.stdout)["written"] is True

    rows = _source_rows(bundle)
    assert len(rows) == 2
    assert {row["media_type"] for row in rows} == {"image/jpeg"}
    assert {row["pixel_width"] for row in rows} == {240, 260}
    assert {row["color_space"] for row in rows} == {"Grayscale"}

    verified_bundle = _run(home, "export-verify", str(bundle))
    assert verified_bundle.returncode == 0, verified_bundle.stderr
    assert json.loads(verified_bundle.stdout)["ok"] is True


def test_corrupt_png_and_unsupported_bytes_are_structured_failures(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    good = tmp_path / "good.png"
    _write_rgba_png(good, 120, 80)
    data = good.read_bytes()
    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(data[: len(data) // 2])

    verified = _run(home, "verify", str(corrupt))
    assert verified.returncode == 0, verified.stderr
    assert json.loads(verified.stdout)["media_type"] == "image/png"

    segmented = _run(
        home,
        "segment",
        str(corrupt),
        "--label",
        "piece-a",
        "--foreground-threshold",
        "100",
        "--code-version",
        "test-code",
    )
    assert segmented.returncode == 1
    failure = json.loads(segmented.stdout)
    assert failure["record"] == "RasterDecodeFailure"
    assert failure["kind"] == "corrupt"
    assert failure["envelope"]["decoder_name"] == "pillow"
    assert '"stage":"decode"' in failure["envelope"]["parameter_blob"]

    gif = tmp_path / "fragment.gif"
    gif.write_bytes(b"GIF89a" + b"\x00" * 32)
    unsupported = _run(home, "verify", str(gif))
    assert unsupported.returncode == 1
    assert json.loads(unsupported.stdout)["record"] == "UnsupportedMediaType"
