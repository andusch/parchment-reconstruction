"""End-to-end tests for the v6 matcher, pixel-space assembly, and renderer.

The fixture is a synthetic multi-fragment sheet with irregular pieces cut
from one canvas. The full pipeline runs through the real CLI:
``rank --sheet --matcher v6 --project`` -> ``assemble --project
--pixel-space`` -> ``render-assembly`` -> ``decide`` -> ``export`` ->
``export-verify``. All fixtures are generated with Pillow under tmp_path.
No read of ``data/``, ``scans/``, ``real_data/``, or model weights. Every
result is a synthetic-fixture result; no real-manuscript accuracy is claimed.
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
    """Four irregular pieces cut from one 800x600 canvas.

    The pieces share boundaries: piece 0 and 1 share a vertical wavy edge,
    piece 2 and 3 share a horizontal wavy edge. The gaps between the pairs
    mean only the true adjacent pairs should join with high scores.
    """
    img = Image.new("L", (800, 600), 20)
    draw = ImageDraw.Draw(img)
    # Piece 0: left-top, with a wavy right edge.
    draw.polygon(
        [
            (40, 40),
            (200, 40),
            (210, 100),
            (195, 160),
            (210, 220),
            (200, 280),
            (40, 280),
        ],
        fill=215,
    )
    # Piece 1: right-top, sharing the wavy edge with piece 0 (offset by gap).
    draw.polygon(
        [
            (230, 40),
            (400, 40),
            (400, 280),
            (230, 280),
            (240, 220),
            (225, 160),
            (240, 100),
        ],
        fill=205,
    )
    # Piece 2: left-bottom, with a wavy top edge.
    draw.polygon(
        [(40, 340), (200, 330), (210, 380), (195, 420), (200, 480), (40, 480)],
        fill=225,
    )
    # Piece 3: right-bottom.
    draw.polygon(
        [(230, 340), (400, 330), (400, 480), (230, 480), (240, 420), (225, 380)],
        fill=195,
    )
    img.save(path, "PNG")


def _query(project: Path, sql: str) -> list[tuple[object, ...]]:
    connection = sqlite3.connect(project / "records.sqlite")
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def test_v6_pixel_pipeline_rank_assemble_render_export(tmp_path: Path) -> None:
    """Full pipeline: rank --matcher v6 -> assemble --pixel-space -> render."""
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "sheet.png"
    _write_sheet(sheet)
    project = tmp_path / "project"

    init = _run(home, "project", "init", str(project))
    assert init.returncode == 0, init.stderr

    # Rank with the v6 vectorized matcher.
    rank = _run(
        home,
        "rank",
        "--sheet",
        str(sheet),
        "--foreground-threshold",
        "128",
        "--foreground",
        "light",
        "--min-area-px",
        "500",
        "--matcher",
        "v6",
        "--code-version",
        "test-code",
        "--project",
        str(project),
    )
    assert rank.returncode == 0, rank.stderr
    rank_records = _records(rank.stdout)
    join_orders = [r for r in rank_records if r.get("record") == "physical_join_order"]
    assert len(join_orders) == 1
    hypothesis_count = join_orders[0].get("hypothesis_count", 0)
    assert isinstance(hypothesis_count, int) and hypothesis_count > 0

    # Verify the v6 algorithm version is recorded.
    envelopes = _query(
        project,
        "SELECT algorithm_version FROM provenance_envelope "
        "WHERE algorithm_name = 'pairwise_rigid_join'",
    )
    assert any(row[0] == "6" for row in envelopes), envelopes

    # Assemble in pixel space.
    assemble = _run(
        home,
        "assemble",
        "--project",
        str(project),
        "--pixel-space",
        "--min-width-px",
        "0",
        "--max-width-px",
        "800",
        "--min-height-px",
        "0",
        "--max-height-px",
        "600",
        "--code-version",
        "test-code",
    )
    assert assemble.returncode == 0, assemble.stderr
    assemble_records = _records(assemble.stdout)
    pixel_orders = [
        r for r in assemble_records if r.get("record") == "pixel_assembly_order"
    ]
    assert len(pixel_orders) == 1
    assert pixel_orders[0].get("length_unit") == "px"
    assert pixel_orders[0].get("calibration") == "absent"
    assembly_count = pixel_orders[0].get("assembly_count", 0)
    assert isinstance(assembly_count, int) and assembly_count >= 1

    # Verify no calibration row was invented.
    calibrations = _query(project, "SELECT COUNT(*) FROM calibration_observation")
    assert calibrations[0][0] == 0

    # Verify assemblies are stored.
    assemblies = _query(project, "SELECT COUNT(*) FROM assembly_hypothesis")
    assert assemblies[0][0] >= 1

    # Render the top assembly.
    preview = tmp_path / "preview.png"
    render = _run(
        home,
        "render-assembly",
        "--project",
        str(project),
        "--out",
        str(preview),
    )
    assert render.returncode == 0, render.stderr
    assert preview.exists()
    render_records = _records(render.stdout)
    render_record = [r for r in render_records if r.get("record") == "AssemblyRender"]
    assert len(render_record) == 1
    assert render_record[0].get("ground_truth_drawn") is False
    assert render_record[0].get("placed_fragment_count", 0) >= 2

    # The preview is a valid PNG with nonzero size.
    with Image.open(preview) as img:
        assert img.size[0] > 0 and img.size[1] > 0

    # Decide, export, export-verify.
    assembly_rows = _query(project, "SELECT id FROM assembly_hypothesis LIMIT 1")
    assert len(assembly_rows) == 1
    assembly_id = str(assembly_rows[0][0])
    decide = _run(
        home,
        "decide",
        "--project",
        str(project),
        "--target",
        assembly_id,
        "--decision",
        "defer",
    )
    assert decide.returncode == 0, decide.stderr

    bundle = tmp_path / "bundle"
    export = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(bundle),
        "--type",
        "audit",
    )
    assert export.returncode == 0, export.stderr

    verify = _run(home, "export-verify", str(bundle))
    assert verify.returncode == 0, verify.stderr
    verify_records = _records(verify.stdout)
    assert any(r.get("ok") is True for r in verify_records)


def test_assemble_without_pixel_space_still_reports_missing_scale(
    tmp_path: Path,
) -> None:
    """Without --pixel-space, assemble --project reports MissingScale."""
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "sheet.png"
    _write_sheet(sheet)
    project = tmp_path / "project"

    init = _run(home, "project", "init", str(project))
    assert init.returncode == 0, init.stderr

    rank = _run(
        home,
        "rank",
        "--sheet",
        str(sheet),
        "--foreground-threshold",
        "128",
        "--foreground",
        "light",
        "--min-area-px",
        "500",
        "--matcher",
        "v6",
        "--code-version",
        "test-code",
        "--project",
        str(project),
    )
    assert rank.returncode == 0, rank.stderr

    # Without --pixel-space and without calibration, MissingScale is reported.
    assemble = _run(
        home,
        "assemble",
        "--project",
        str(project),
        "--min-width-mm",
        "0",
        "--max-width-mm",
        "100",
        "--min-height-mm",
        "0",
        "--max-height-mm",
        "100",
        "--code-version",
        "test-code",
    )
    assert assemble.returncode == 1
    records = _records(assemble.stdout)
    missing = [r for r in records if r.get("record") == "MissingScale"]
    assert len(missing) == 1
    assert missing[0].get("status") == "no_placement_stored"

    # No assembly was stored.
    assemblies = _query(project, "SELECT COUNT(*) FROM assembly_hypothesis")
    assert assemblies[0][0] == 0


def test_pixel_space_refuses_missing_bounds(tmp_path: Path) -> None:
    """--pixel-space without pixel bounds is refused."""
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "sheet.png"
    _write_sheet(sheet)
    project = tmp_path / "project"

    init = _run(home, "project", "init", str(project))
    assert init.returncode == 0, init.stderr

    rank = _run(
        home,
        "rank",
        "--sheet",
        str(sheet),
        "--foreground-threshold",
        "128",
        "--foreground",
        "light",
        "--min-area-px",
        "500",
        "--matcher",
        "v6",
        "--code-version",
        "test-code",
        "--project",
        str(project),
    )
    assert rank.returncode == 0, rank.stderr

    assemble = _run(
        home,
        "assemble",
        "--project",
        str(project),
        "--pixel-space",
        "--code-version",
        "test-code",
    )
    assert assemble.returncode != 0


def test_matcher_v4_remains_the_default(tmp_path: Path) -> None:
    """Without --matcher, rank uses v4 and records algorithm version 4."""
    home = tmp_path / "home"
    home.mkdir()
    sheet = tmp_path / "sheet.png"
    _write_sheet(sheet)
    project = tmp_path / "project"

    init = _run(home, "project", "init", str(project))
    assert init.returncode == 0, init.stderr

    rank = _run(
        home,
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
        "--project",
        str(project),
    )
    assert rank.returncode == 0, rank.stderr

    envelopes = _query(
        project,
        "SELECT algorithm_version FROM provenance_envelope "
        "WHERE algorithm_name = 'pairwise_rigid_join'",
    )
    assert any(row[0] == "4" for row in envelopes), envelopes
    assert not any(row[0] == "6" for row in envelopes), envelopes
