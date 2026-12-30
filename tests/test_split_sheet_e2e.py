"""End-to-end split-sheet and blocker-fix tests through the real CLI.

All fixtures are synthetic, generated with Pillow and numpy under
tmp_path. Tests run through ``python -m prw.cli``. No read of ``data/``,
``scans/``, ``real_data/``, or model weights. Every result is a
synthetic-fixture result; no real-manuscript accuracy is claimed.
"""

from __future__ import annotations

import json
import os
import sqlite3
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

_BOXES = (
    (20, 20, 120, 100),
    (160, 20, 260, 100),
    (300, 20, 400, 100),
    (20, 150, 120, 230),
    (160, 150, 260, 230),
    (300, 150, 400, 230),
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


def _records(stdout: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in stdout.splitlines() if line.strip()]


def _write_sheet(path: Path, *, dark: bool) -> None:
    """Six pieces on one 600x400 canvas, plus one sub-minimum speck."""
    array = np.full((400, 600), 235 if dark else 0, dtype=np.uint8)
    for index, (x0, y0, x1, y1) in enumerate(_BOXES):
        value = 40 + index * 10 if dark else 215 - index * 10
        array[y0:y1, x0:x1] = value
    array[300:305, 300:305] = 30 if dark else 225
    Image.fromarray(array, "L").save(path, "PNG")


def _write_single(path: Path, boxes: tuple[tuple[int, int, int, int], ...]) -> None:
    array = np.zeros((140, 140), dtype=np.uint8)
    for x0, y0, x1, y1 in boxes:
        array[y0:y1, x0:x1] = 230
    Image.fromarray(array, "L").save(path, "PNG")


def _table_count(project: Path, table: str) -> int:
    connection = sqlite3.connect(project / "records.sqlite")
    try:
        row = connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()
    finally:
        connection.close()
    return int(row[0])


def _source_rows(project: Path) -> list[dict[str, object]]:
    connection = sqlite3.connect(project / "records.sqlite")
    try:
        rows = connection.execute(
            'SELECT "group_scan", "media_type" FROM "source_image"'
        ).fetchall()
    finally:
        connection.close()
    return [{"group_scan": bool(row[0]), "media_type": row[1]} for row in rows]


def test_split_sheet_cli_splits_six_pieces_in_both_polarities(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    images = tmp_path / "images"
    images.mkdir()
    for dark in (True, False):
        sheet = images / ("dark.png" if dark else "light.png")
        _write_sheet(sheet, dark=dark)
        completed = _run(
            home,
            "split-sheet",
            str(sheet),
            "--foreground-threshold",
            "128",
            "--foreground",
            "dark" if dark else "light",
            "--code-version",
            "test-code",
        )
        assert completed.returncode == 0, completed.stderr
        records = _records(completed.stdout)
        assert len(records) == 1
        payload = records[0]
        assert payload["record"] == "SheetSplit"
        assert payload["fragment_count"] == 6
        assert payload["component_count"] == 7
        assert payload["excluded_below_min_area"] == 1
        assert payload["group_scan"] is True
        assert payload["algorithm_name"] == "sheet_split"
        assert payload["algorithm_version"] == "1"
        labels = [item["label"] for item in payload["fragments"]]
        assert labels == [f"{sheet.stem}-{index + 1:04d}" for index in range(6)]
        for item in payload["fragments"]:
            assert item["epistemic_class"] == "interpretation"
            assert item["producer"] == "machine"
            assert item["frame"] == "source_pixels"
            assert len(item["polygon"]) == 4
        blob = json.loads(payload["envelope"]["parameter_blob"])
        assert blob["foreground"] == ("dark" if dark else "light")
        assert blob["opencv_version"]
        assert payload["envelope"]["decoder_name"] == "pillow"


def test_split_sheet_project_pipeline_survives_rank_decide_export(
    tmp_path: Path,
) -> None:
    """Six outlines with group_scan=True, then rank, decide, export."""
    home = tmp_path / "home"
    home.mkdir()
    images = tmp_path / "images"
    images.mkdir()
    for dark in (True, False):
        tag = "dark" if dark else "light"
        sheet = images / f"{tag}.png"
        _write_sheet(sheet, dark=dark)
        project = tmp_path / f"project-{tag}"
        crops = tmp_path / f"crops-{tag}"
        bundle = tmp_path / f"bundle-{tag}"
        initialized = _run(home, "project", "init", str(project))
        assert initialized.returncode == 0, initialized.stderr
        threshold = "128"
        split = _run(
            home,
            "split-sheet",
            str(sheet),
            "--foreground-threshold",
            threshold,
            "--foreground",
            tag,
            "--code-version",
            "test-code",
            "--out-dir",
            str(crops),
            "--project",
            str(project),
        )
        assert split.returncode == 0, split.stderr
        payload = _records(split.stdout)[0]
        assert payload["record"] == "SheetSplit"
        assert payload["fragment_count"] == 6
        rows = _source_rows(project)
        assert len(rows) == 1
        assert rows[0]["group_scan"] is True
        assert _table_count(project, "fragment") == 6
        assert _table_count(project, "fragment_outline_revision") == 6
        manifest = json.loads((crops / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["fragment_count"] == 6
        rank_threshold = str(manifest["suggested_rank_foreground_threshold"])
        rank_args = ["rank"]
        for entry in manifest["fragments"]:
            rank_args += ["--image", entry["label"], str(crops / entry["file"])]
        rank_args += [
            "--foreground-threshold",
            rank_threshold,
            "--code-version",
            "test-code",
            "--max-candidates-per-pair",
            "4",
            "--project",
            str(project),
        ]
        ranked = _run(home, *rank_args)
        assert ranked.returncode == 0, ranked.stderr
        order = _records(ranked.stdout)[-1]
        assert order["record"] == "physical_join_order"
        assert order["hypothesis_count"] > 0
        join_id = order["joins"][0]["id"]
        decided = _run(
            home,
            "decide",
            "--project",
            str(project),
            "--target",
            join_id,
            "--decision",
            "defer",
        )
        assert decided.returncode == 0, decided.stderr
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
        verified = _run(home, "export-verify", str(bundle))
        assert verified.returncode == 0, verified.stderr
        assert json.loads(verified.stdout)["ok"] is True
        checked = _run(home, "project", "verify", str(project))
        assert checked.returncode == 0, checked.stderr
        assert json.loads(checked.stdout)["ok"] is True
        source_jsonl = (bundle / "records" / "source_image.jsonl").read_text(
            encoding="utf-8"
        )
        exported_rows = [json.loads(line) for line in source_jsonl.splitlines()]
        assert any(row["group_scan"] is True for row in exported_rows)


def test_rank_project_skip_failed_mask_stores_only_kept_sources(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    images = tmp_path / "images"
    images.mkdir()
    good_a = images / "good-a.png"
    good_b = images / "good-b.png"
    bad = images / "bad.png"
    _write_single(good_a, ((30, 30, 90, 90),))
    _write_single(good_b, ((40, 20, 120, 100),))
    _write_single(bad, ((10, 10, 40, 40), (70, 70, 100, 100)))
    project = tmp_path / "project"
    assert _run(home, "project", "init", str(project)).returncode == 0
    ranked = _run(
        home,
        "rank",
        "--image",
        "good-a",
        str(good_a),
        "--image",
        "bad",
        str(bad),
        "--image",
        "good-b",
        str(good_b),
        "--foreground-threshold",
        "100",
        "--code-version",
        "test-code",
        "--skip-failed-mask",
        "--max-candidates-per-pair",
        "4",
        "--project",
        str(project),
    )
    assert ranked.returncode == 0, ranked.stderr
    records = _records(ranked.stdout)
    skipped = [item for item in records if item["record"] == "SkippedFragment"]
    assert len(skipped) == 1
    assert skipped[0]["label"] == "bad"
    assert skipped[0]["kind"] == "multiple_components"
    assert records[-1]["record"] == "physical_join_order"
    assert _table_count(project, "fragment") == 2
    rows = _source_rows(project)
    assert len(rows) == 2
    assert all(row["group_scan"] is False for row in rows)
    checked = _run(home, "project", "verify", str(project))
    assert checked.returncode == 0, checked.stderr
    assert json.loads(checked.stdout)["ok"] is True


def test_rank_project_without_skip_still_stops_on_a_failed_mask(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    images = tmp_path / "images"
    images.mkdir()
    good = images / "good.png"
    bad = images / "bad.png"
    _write_single(good, ((30, 30, 90, 90),))
    _write_single(bad, ((10, 10, 40, 40), (70, 70, 100, 100)))
    project = tmp_path / "project"
    assert _run(home, "project", "init", str(project)).returncode == 0
    ranked = _run(
        home,
        "rank",
        "--image",
        "good",
        str(good),
        "--image",
        "bad",
        str(bad),
        "--foreground-threshold",
        "100",
        "--code-version",
        "test-code",
        "--project",
        str(project),
    )
    assert ranked.returncode == 1
    assert _records(ranked.stdout)[0]["record"] == "FailedSegmentation"


def test_edge_succeeds_in_source_pixels_without_a_scale(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    images = tmp_path / "images"
    images.mkdir()
    piece = images / "piece.png"
    _write_single(piece, ((30, 30, 90, 90),))
    traced = _run(
        home,
        "edge",
        str(piece),
        "--label",
        "piece",
        "--foreground-threshold",
        "100",
        "--code-version",
        "test-code",
    )
    assert traced.returncode == 0, traced.stderr
    payload = json.loads(traced.stdout)
    assert payload["record"] == "ChordEdges"
    assert payload["edges"]
    blob = json.loads(payload["envelope"]["parameter_blob"])
    assert blob["length_unit"] == "px"
    assert blob["minimum_edge_length_px"] == 0.0
    assert "minimum_edge_length_mm" not in blob
    refused = _run(
        home,
        "edge",
        str(piece),
        "--label",
        "piece",
        "--foreground-threshold",
        "100",
        "--code-version",
        "test-code",
        "--minimum-edge-length-mm",
        "5",
    )
    assert refused.returncode == 2
    assert refused.stdout == ""
    assert "pixels_per_mm" in refused.stderr
