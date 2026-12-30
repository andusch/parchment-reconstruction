"""End-to-end rank --sheet tests through the real CLI.

The fixture is a synthetic multi-fragment sheet with irregular and
diagonal pieces, small specks below the split minimum area, and interior
dark ink spots that enclose background inside pieces. Every kept piece
must flow through split, rank --sheet --project, decide, export, and
export-verify without being dropped to a speck or an enclosed-ink
failure. All fixtures are generated with Pillow under tmp_path. No read
of ``data/``, ``scans/``, ``real_data/``, or model weights. Every result
is a synthetic-fixture result; no real-manuscript accuracy is claimed.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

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


def _records(stdout: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in stdout.splitlines() if line.strip()]


def _write_sheet(path: Path) -> None:
    """Six kept pieces plus three specks on one 900x700 canvas.

    The pieces include two diagonal polygons, an L shape, and a rectangle
    with three interior dark ink spots that enclose background. The specks
    are below the 500 px split minimum and sit away from every piece.
    """
    img = Image.new("L", (900, 700), 20)
    draw = ImageDraw.Draw(img)
    draw.rectangle([60, 60, 220, 200], fill=215)
    draw.polygon([(300, 90), (420, 40), (470, 160), (350, 210)], fill=205)
    draw.rectangle([540, 60, 700, 130], fill=225)
    draw.rectangle([540, 60, 610, 260], fill=225)
    draw.rectangle([60, 320, 260, 520], fill=210)
    draw.ellipse([110, 380, 150, 420], fill=30)
    draw.ellipse([190, 440, 220, 470], fill=30)
    draw.rectangle([140, 470, 165, 495], fill=30)
    draw.polygon([(360, 380), (480, 340), (520, 460), (400, 500)], fill=195)
    draw.rectangle([620, 420, 760, 560], fill=220)
    draw.rectangle([820, 60, 827, 67], fill=240)
    draw.rectangle([840, 620, 844, 624], fill=240)
    draw.rectangle([80, 620, 85, 625], fill=240)
    img.save(path, "PNG")


def _query(project: Path, sql: str) -> list[tuple[object, ...]]:
    connection = sqlite3.connect(project / "records.sqlite")
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def _split_args(sheet: Path, project: Path | None) -> list[str]:
    args = [
        "split-sheet",
        str(sheet),
        "--foreground-threshold",
        "128",
        "--foreground",
        "light",
        "--min-area-px",
        "500",
        "--code-version",
        "test-code",
    ]
    if project is not None:
        args += ["--project", str(project)]
    return args


def _rank_sheet_args(sheet: Path, project: Path | None) -> list[str]:
    args = [
        "rank",
        "--sheet",
        str(sheet),
        "--foreground-threshold",
        "128",
        "--foreground",
        "light",
        "--min-area-px",
        "500",
        "--code-version",
        "test-code",
        "--max-candidates-per-pair",
        "4",
    ]
    if project is not None:
        args += ["--project", str(project)]
    return args


def test_rank_sheet_ranks_every_kept_piece_through_export(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "sheet.png"
    _write_sheet(sheet)
    project = tmp_path / "project"
    bundle = tmp_path / "bundle"
    assert _run(home, "project", "init", str(project)).returncode == 0

    split = _run(home, *_split_args(sheet, project))
    assert split.returncode == 0, split.stderr
    payload = _records(split.stdout)[0]
    assert payload["record"] == "SheetSplit"
    assert payload["fragment_count"] == 6
    assert payload["excluded_below_min_area"] == 3
    assert payload["group_scan"] is True
    assert payload["enclosed_background_regions"] >= 3
    split_ids = {item["fragment_id"] for item in payload["fragments"]}
    split_labels = {item["label"] for item in payload["fragments"]}

    ranked = _run(home, *_rank_sheet_args(sheet, project))
    assert ranked.returncode == 0, ranked.stderr
    records = _records(ranked.stdout)
    # The rank --sheet path never emits SkippedFragment (that record exists
    # only in the --image pool path); this guards against a regression that
    # routes sheet ranking through crop re-segmentation. The load-bearing
    # anchor is len(cited) == 6 below: every kept piece is cited by a join.
    skipped = [item for item in records if item["record"] == "SkippedFragment"]
    assert skipped == []
    order = records[-1]
    assert order["record"] == "physical_join_order"
    assert order["hypothesis_count"] > 0
    assert order["length_unit"] == "px"
    assert order["frame"] == "source_pixels"

    fragments = _query(
        project, 'SELECT "id", "label", "identification_status" FROM "fragment"'
    )
    assert len(fragments) == 6
    assert {row[0] for row in fragments} == split_ids
    assert {row[1] for row in fragments} == split_labels
    assert {row[2] for row in fragments} == {"detected"}
    sources = _query(project, 'SELECT "group_scan" FROM "source_image"')
    assert len(sources) == 1
    assert bool(sources[0][0]) is True
    joins = _query(
        project, 'SELECT "fragment_a_id", "fragment_b_id" FROM "join_hypothesis"'
    )
    assert len(joins) == order["hypothesis_count"]
    cited = {row[0] for row in joins} | {row[1] for row in joins}
    assert cited <= split_ids
    assert len(cited) == 6
    assert _query(project, 'SELECT COUNT(*) FROM "edge_arc"')[0][0] > 0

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


def test_rank_sheet_and_split_sheet_coexist_in_either_order(
    tmp_path: Path,
) -> None:
    """Both command orders work on one project; content-derived rows agree.

    Status events append with random ids, so the status_event tables of the
    two orders differ; the content-derived rows (fragments, outlines, the
    source row) are byte-identical, which is what makes either order safe.
    """
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "sheet.png"
    _write_sheet(sheet)
    project = tmp_path / "project"
    assert _run(home, "project", "init", str(project)).returncode == 0

    ranked = _run(home, *_rank_sheet_args(sheet, project))
    assert ranked.returncode == 0, ranked.stderr
    split = _run(home, *_split_args(sheet, project))
    assert split.returncode == 0, split.stderr
    again = _run(home, *_rank_sheet_args(sheet, project))
    assert again.returncode == 0, again.stderr
    payload = _records(split.stdout)[0]
    labels = {item["label"] for item in payload["fragments"]}
    ids = {item["fragment_id"] for item in payload["fragments"]}
    stored = _query(
        project, 'SELECT "id", "label", "identification_status" FROM "fragment"'
    )
    assert {row[1] for row in stored} == labels
    assert {row[0] for row in stored} == ids
    assert len(stored) == 6
    assert {row[2] for row in stored} == {"detected"}
    sources = _query(project, 'SELECT "group_scan" FROM "source_image"')
    assert len(sources) == 1
    assert bool(sources[0][0]) is True
    outlines = _query(project, 'SELECT COUNT(*) FROM "fragment_outline_revision"')
    assert outlines[0][0] == 6


def test_rank_sheet_in_memory_without_a_project(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "sheet.png"
    _write_sheet(sheet)
    ranked = _run(home, *_rank_sheet_args(sheet, None))
    assert ranked.returncode == 0, ranked.stderr
    order = _records(ranked.stdout)[-1]
    assert order["record"] == "physical_join_order"
    assert order["hypothesis_count"] > 0
    assert order["length_unit"] == "px"


def test_rank_sheet_refuses_incompatible_flags(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "sheet.png"
    _write_sheet(sheet)
    base = [
        "rank",
        "--sheet",
        str(sheet),
        "--foreground-threshold",
        "128",
        "--code-version",
        "test-code",
    ]

    combined = _run(home, *base, "--image", "piece", str(sheet))
    assert combined.returncode == 2
    assert "--image" in combined.stderr

    scaled = _run(home, *base, "--pixels-per-mm", "10", "--uncertainty", "0.1")
    assert scaled.returncode == 2
    assert "source pixels" in scaled.stderr

    skipped = _run(home, *base, "--skip-failed-mask")
    assert skipped.returncode == 2
    assert "skip-failed-mask" in skipped.stderr

    minimum = _run(home, *base, "--minimum-edge-length-mm", "5")
    assert minimum.returncode == 2
    assert "pixels_per_mm" in minimum.stderr

    neither = _run(
        home, "rank", "--foreground-threshold", "128", "--code-version", "test-code"
    )
    assert neither.returncode == 2
    assert "--image or --sheet" in neither.stderr

    outlined = _run(
        home,
        *base,
        "--outline",
        "piece=poly.json",
        "--operator-id",
        "op",
        "--session-id",
        "s",
    )
    assert outlined.returncode == 2
    assert "--outline" in outlined.stderr

    treated = _run(
        home, *base, "--enclosed-background-treatment", "fill_without_4_interior"
    )
    assert treated.returncode == 2
    assert "treatment" in treated.stderr

    image_expected = _run(
        home,
        "rank",
        "--image",
        "piece",
        str(sheet),
        "--foreground-threshold",
        "128",
        "--code-version",
        "test-code",
        "--expected",
        "sha256:" + "0" * 64,
    )
    assert image_expected.returncode == 2
    assert "--expected applies only to --sheet" in image_expected.stderr


def _write_single_piece_sheet(path: Path) -> None:
    img = Image.new("L", (300, 300), 20)
    draw = ImageDraw.Draw(img)
    draw.rectangle([60, 60, 240, 240], fill=220)
    img.save(path, "PNG")


def test_rank_sheet_single_fragment_sheet_completes_with_no_joins(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "single.png"
    _write_single_piece_sheet(sheet)
    project = tmp_path / "project"
    assert _run(home, "project", "init", str(project)).returncode == 0

    ranked = _run(home, *_rank_sheet_args(sheet, project))
    assert ranked.returncode == 0, ranked.stderr
    order = _records(ranked.stdout)[-1]
    assert order["record"] == "physical_join_order"
    assert order["hypothesis_count"] == 0
    fragments = _query(project, 'SELECT "identification_status" FROM "fragment"')
    assert len(fragments) == 1
    sources = _query(project, 'SELECT "group_scan" FROM "source_image"')
    assert len(sources) == 1
    assert bool(sources[0][0]) is False

    refused = _run(
        home,
        *_rank_sheet_args(sheet, project),
        "--decision",
        "1=defer",
    )
    assert refused.returncode == 2
    assert "position" in refused.stderr


def test_rank_sheet_reports_a_sheet_with_no_kept_components(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "empty.png"
    Image.new("L", (200, 200), 20).save(sheet, "PNG")
    ranked = _run(home, *_rank_sheet_args(sheet, None))
    assert ranked.returncode == 1
    payload = _records(ranked.stdout)[0]
    assert payload["record"] == "FailedSheetSplit"
    assert payload["kind"] == "no_components"


def test_rank_sheet_expected_hash_mismatch_is_an_integrity_failure(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "sheet.png"
    _write_sheet(sheet)
    ranked = _run(
        home,
        *_rank_sheet_args(sheet, None),
        "--expected",
        "sha256:" + "0" * 64,
    )
    assert ranked.returncode == 1
    payload = _records(ranked.stdout)[0]
    assert payload["record"] == "IntegrityFailure"


def test_rank_sheet_decision_is_stored_with_the_project(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "sheet.png"
    _write_sheet(sheet)
    project = tmp_path / "project"
    assert _run(home, "project", "init", str(project)).returncode == 0
    ranked = _run(home, *_rank_sheet_args(sheet, project), "--decision", "1=defer")
    assert ranked.returncode == 0, ranked.stderr
    decisions = _query(project, 'SELECT "decision" FROM "validation_decision"')
    assert len(decisions) == 1
    assert decisions[0][0] == "defer"
