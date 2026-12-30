"""End-to-end headless path: import, outlines, bounded joins, review, assembly, export.

All fixtures are synthetic. Tests run through the real CLI entry point
(``python -m prw.cli``). No read of ``data/``, ``scans/``, ``real_data/``,
TIFF sources, or model weights. Every result is a synthetic-fixture result;
no real-manuscript accuracy is claimed.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from prw.fixture_tiff import write_fixture_tiff
from prw.synthetic_tear import generate_synthetic_leaf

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


def _leaf(tmp_path: Path) -> list[Path]:
    generate_synthetic_leaf(
        tmp_path / "benchmarks",
        images_dir=tmp_path / "images",
        missing_fragment_percentage=0.0,
        edge_erosion=0.0,
        rotation=0.0,
        lighting_variation=0.0,
        random_seed=3,
        code_version="test-code",
    )
    fragments = sorted((tmp_path / "images").glob("fragment-*.tif"))
    assert len(fragments) >= 3
    return fragments


def _rank_args(fragments: list[Path], *extra: str) -> tuple[str, ...]:
    return (
        "rank",
        "--image",
        "piece-a",
        str(fragments[0]),
        "--image",
        "piece-b",
        str(fragments[2]),
        "--foreground-threshold",
        "1",
        "--code-version",
        "test-code",
        "--pixels-per-mm",
        "10",
        "--uncertainty",
        "0.1",
        "--minimum-edge-length-mm",
        "6",
        *extra,
    )


def _assemble_args(project: Path, *extra: str) -> tuple[str, ...]:
    return (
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
        *extra,
    )


def _init_project(home: Path, project: Path) -> None:
    init = _run(home, "project", "init", str(project))
    assert init.returncode == 0, init.stderr


def _table_rows(project: Path, table: str) -> list[dict[str, object]]:
    import sqlite3

    connection = sqlite3.connect(project / "records.sqlite")
    try:
        rows = connection.execute(f'SELECT * FROM "{table}"').fetchall()
        columns = [
            item[1] for item in connection.execute(f'PRAGMA table_info("{table}")')
        ]
        return [dict(zip(columns, row, strict=True)) for row in rows]
    finally:
        connection.close()


def test_full_path_export_holds_all_row_types(tmp_path: Path) -> None:
    """Images, rank --project, decide, assemble --project, export, export-verify.

    The export holds source, outline, join, decision, assembly, and status
    rows. This is a synthetic-fixture result.
    """
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    project = tmp_path / "project"
    _init_project(home, project)

    ranked = _run(home, *_rank_args(fragments, "--project", str(project)))
    assert ranked.returncode == 0, ranked.stderr
    printed = json.loads(ranked.stdout)
    assert printed["record"] == "physical_join_order"
    assert printed["hypothesis_count"] > 0
    join_id = printed["joins"][0]["id"]

    # Source rows were written by rank --project.
    sources = _table_rows(project, "source_image")
    assert len(sources) == 2
    for row in sources:
        assert row["face"] == "unknown"
        assert row["protocol_version"] == "unknown"
        assert row["group_scan"] == 0
        assert row["media_type"] == "image/tiff"
        assert str(row["content_hash"]).startswith("sha256:")
        assert row["pixel_width"] > 0
        assert row["pixel_height"] > 0
        assert row["color_space"] in {
            "WhiteIsZero",
            "BlackIsZero",
            "RGB",
            "Palette",
        }

    # Rerunning rank --project does not fail on or duplicate source rows.
    again = _run(home, *_rank_args(fragments, "--project", str(project)))
    assert again.returncode == 0, again.stderr
    assert len(_table_rows(project, "source_image")) == 2

    # Decide on a stored join.
    decided = _run(
        home,
        "decide",
        "--project",
        str(project),
        "--target",
        join_id,
        "--decision",
        "accept",
    )
    assert decided.returncode == 0, decided.stderr

    # Assemble from the project store.
    assembled = _run(home, *_assemble_args(project))
    assert assembled.returncode == 0, assembled.stderr
    assembly_payload = json.loads(assembled.stdout)
    assert assembly_payload["record"] == "AssemblySearch"

    # The project now stores assemblies with proposed status events.
    assemblies = _table_rows(project, "assembly_hypothesis")
    assert assemblies, "assemble --project stores assemblies"
    status_targets = {row["target_id"] for row in _table_rows(project, "status_event")}
    for row in assemblies:
        assert row["id"] in status_targets, "each assembly has a status event"

    # Export and export-verify.
    out = tmp_path / "bundle"
    exported = _run(home, "export", "--project", str(project), "--out", str(out))
    assert exported.returncode == 0, exported.stderr
    verified = _run(home, "export-verify", str(out))
    assert verified.returncode == 0, verified.stderr

    # The export holds every required row type.
    for name in (
        "source_image",
        "fragment_outline_revision",
        "join_hypothesis",
        "validation_decision",
        "assembly_hypothesis",
        "status_event",
    ):
        path = out / "records" / f"{name}.jsonl"
        assert path.is_file(), f"export holds {name}"
        content = path.read_text(encoding="utf-8").strip()
        assert content, f"export {name} is non-empty"


def test_rejected_join_not_used_by_next_assembly(tmp_path: Path) -> None:
    """A rejected join that was previously used is not used by the next assembly."""
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    project = tmp_path / "project"
    _init_project(home, project)

    ranked = _run(home, *_rank_args(fragments, "--project", str(project)))
    assert ranked.returncode == 0, ranked.stderr
    printed = json.loads(ranked.stdout)
    join_id = printed["joins"][0]["id"]

    first = _run(home, *_assemble_args(project))
    assert first.returncode == 0, first.stderr
    first_payload = json.loads(first.stdout)
    first_assembly_joins: set[str] = set()
    for assembly in first_payload.get("assemblies", []):
        first_assembly_joins.update(str(item) for item in assembly["join_ids"])

    # Reject a join that was used by the first assembly.
    if join_id in first_assembly_joins:
        rejected = _run(
            home,
            "decide",
            "--project",
            str(project),
            "--target",
            join_id,
            "--decision",
            "reject",
        )
        assert rejected.returncode == 0, rejected.stderr

        second = _run(home, *_assemble_args(project))
        assert second.returncode == 0, second.stderr
        second_payload = json.loads(second.stdout)
        for assembly in second_payload.get("assemblies", []):
            assert join_id not in {str(item) for item in assembly["join_ids"]}, (
                "a rejected join is not used by the next assembly"
            )


def test_stored_assembly_can_be_deferred(tmp_path: Path) -> None:
    """A stored assembly can be deferred with prw decide."""
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    project = tmp_path / "project"
    _init_project(home, project)

    ranked = _run(home, *_rank_args(fragments, "--project", str(project)))
    assert ranked.returncode == 0, ranked.stderr

    assembled = _run(home, *_assemble_args(project))
    assert assembled.returncode == 0, assembled.stderr
    payload = json.loads(assembled.stdout)
    assemblies = payload.get("assemblies", [])
    assert assemblies, "the stored assembly search produced assemblies"
    assembly_id = assemblies[0]["id"]

    deferred = _run(
        home,
        "decide",
        "--project",
        str(project),
        "--target",
        assembly_id,
        "--decision",
        "defer",
    )
    assert deferred.returncode == 0, deferred.stderr
    decision_payload = json.loads(deferred.stdout)
    assert decision_payload["decision"] == "defer"
    assert decision_payload["target_kind"] == "assembly"

    decisions = _table_rows(project, "validation_decision")
    assert any(
        row["target_hypothesis_id"] == assembly_id and row["decision"] == "defer"
        for row in decisions
    )


def test_assemble_project_reports_missing_scale(tmp_path: Path) -> None:
    """A project with no measured scale reports that clearly, stores no placement."""
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    project = tmp_path / "project"
    _init_project(home, project)

    # Rank in pixel space: no --pixels-per-mm, so no calibration is stored.
    pixel_rank = _run(
        home,
        "rank",
        "--image",
        "piece-a",
        str(fragments[0]),
        "--image",
        "piece-b",
        str(fragments[2]),
        "--foreground-threshold",
        "1",
        "--code-version",
        "test-code",
        "--project",
        str(project),
    )
    assert pixel_rank.returncode == 0, pixel_rank.stderr

    assembled = _run(home, *_assemble_args(project))
    assert assembled.returncode == 1
    payload = json.loads(assembled.stdout)
    assert payload["record"] == "MissingScale"
    assert "no measured scale" in payload["message"].lower()
    assert _table_rows(project, "assembly_hypothesis") == []


def test_candidate_cap_limits_stored_pairs(tmp_path: Path) -> None:
    """No pair has more than K stored candidates."""
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    project = tmp_path / "project"
    _init_project(home, project)

    cap = 2
    ranked = _run(
        home,
        *_rank_args(
            fragments,
            "--project",
            str(project),
            "--max-candidates-per-pair",
            str(cap),
        ),
    )
    assert ranked.returncode == 0, ranked.stderr

    joins = _table_rows(project, "join_hypothesis")
    assert joins, "the capped rank stores joins"
    pair_counts: dict[tuple[str, str], int] = {}
    for row in joins:
        pair = tuple(sorted((str(row["fragment_a_id"]), str(row["fragment_b_id"]))))
        pair_counts[pair] = pair_counts.get(pair, 0) + 1
    for pair, count in pair_counts.items():
        assert count <= cap, f"pair {pair} has {count} > {cap} candidates"

    # The parameter blob records the cap and the policy.
    envelopes = _table_rows(project, "provenance_envelope")
    join_envelopes = [
        row for row in envelopes if row["algorithm_name"] == "pairwise_rigid_join"
    ]
    assert join_envelopes
    blob = json.loads(str(join_envelopes[0]["parameter_blob"]))
    assert blob["candidate_policy"] == "top_k_per_pair"
    assert blob["max_candidates_per_pair"] == cap

    # Without the cap, output is unchanged from the v4 baseline.
    project_uncapped = tmp_path / "project-uncapped"
    _init_project(home, project_uncapped)
    uncapped = _run(home, *_rank_args(fragments, "--project", str(project_uncapped)))
    assert uncapped.returncode == 0, uncapped.stderr
    uncapped_joins = _table_rows(project_uncapped, "join_hypothesis")
    uncapped_counts: dict[tuple[str, str], int] = {}
    for row in uncapped_joins:
        pair = tuple(sorted((str(row["fragment_a_id"]), str(row["fragment_b_id"]))))
        uncapped_counts[pair] = uncapped_counts.get(pair, 0) + 1
    assert any(count > cap for count in uncapped_counts.values()), (
        "the uncapped baseline stores more than K for some pair"
    )


def _failing_mask_image(path: Path) -> None:
    """Write a synthetic image whose mask fails segmentation (no foreground)."""
    width, height = 16, 16
    samples = bytes(width * height)  # all zero: below threshold 1
    path.write_bytes(write_fixture_tiff(width, height, samples))


def _outline_file(path: Path, polygon: list[list[float]]) -> None:
    path.write_text(json.dumps({"polygon": polygon}), encoding="utf-8")


def test_skip_failed_mask_reports_and_continues(tmp_path: Path) -> None:
    """Without an outline, the opt-in flag reports the failure and continues."""
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    failing = tmp_path / "images" / "fragment-failing.tif"
    _failing_mask_image(failing)

    # Without the flag, one failed mask stops the pool.
    stopped = _run(
        home,
        "rank",
        "--image",
        "piece-a",
        str(failing),
        "--image",
        "piece-b",
        str(fragments[0]),
        "--foreground-threshold",
        "1",
        "--code-version",
        "test-code",
    )
    assert stopped.returncode == 1
    assert json.loads(stopped.stdout)["record"] == "FailedSegmentation"

    # With the flag, the failure is reported and the rest continue.
    skipped = _run(
        home,
        "rank",
        "--image",
        "piece-a",
        str(failing),
        "--image",
        "piece-b",
        str(fragments[0]),
        "--image",
        "piece-c",
        str(fragments[2]),
        "--foreground-threshold",
        "1",
        "--code-version",
        "test-code",
        "--skip-failed-mask",
    )
    assert skipped.returncode == 0, skipped.stderr
    lines = [
        json.loads(line) for line in skipped.stdout.strip().splitlines() if line.strip()
    ]
    records = [item.get("record") for item in lines]
    assert "SkippedFragment" in records
    skipped_record = next(
        item for item in lines if item.get("record") == "SkippedFragment"
    )
    assert skipped_record["label"] == "piece-a"
    assert skipped_record["failure"] == "FailedSegmentation"
    assert "physical_join_order" in records


def test_operator_outline_proceeds_in_pixel_and_mm_frames(tmp_path: Path) -> None:
    """A fragment whose mask fails proceeds with a supplied outline."""
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    failing = tmp_path / "images" / "fragment-failing.tif"
    _failing_mask_image(failing)
    outline_path = tmp_path / "outline.json"
    _outline_file(
        outline_path,
        [[2.0, 2.0], [14.0, 2.0], [14.0, 14.0], [2.0, 14.0]],
    )

    # Pixel frame: no scale flags.
    pixel = _run(
        home,
        "rank",
        "--image",
        "piece-a",
        str(failing),
        "--image",
        "piece-b",
        str(fragments[0]),
        "--foreground-threshold",
        "1",
        "--code-version",
        "test-code",
        "--outline",
        f"piece-a={outline_path}",
        "--operator-id",
        "operator-1",
        "--session-id",
        "session-1",
    )
    assert pixel.returncode == 0, pixel.stderr
    pixel_payload = json.loads(pixel.stdout)
    assert pixel_payload["record"] == "physical_join_order"

    # Millimetre frame: with scale flags.
    mm = _run(
        home,
        "rank",
        "--image",
        "piece-a",
        str(failing),
        "--image",
        "piece-b",
        str(fragments[0]),
        "--foreground-threshold",
        "1",
        "--code-version",
        "test-code",
        "--pixels-per-mm",
        "10",
        "--uncertainty",
        "0.1",
        "--outline",
        f"piece-a={outline_path}",
        "--operator-id",
        "operator-1",
        "--session-id",
        "session-1",
    )
    assert mm.returncode == 0, mm.stderr
    mm_payload = json.loads(mm.stdout)
    assert mm_payload["record"] == "physical_join_order"

    # The human outline is stored with producer human and class interpretation.
    project = tmp_path / "project"
    _init_project(home, project)
    stored = _run(
        home,
        "rank",
        "--image",
        "piece-a",
        str(failing),
        "--image",
        "piece-b",
        str(fragments[0]),
        "--foreground-threshold",
        "1",
        "--code-version",
        "test-code",
        "--pixels-per-mm",
        "10",
        "--uncertainty",
        "0.1",
        "--outline",
        f"piece-a={outline_path}",
        "--operator-id",
        "operator-1",
        "--session-id",
        "session-1",
        "--project",
        str(project),
    )
    assert stored.returncode == 0, stored.stderr
    outlines = _table_rows(project, "fragment_outline_revision")
    human = [row for row in outlines if row["producer"] == "human"]
    assert human, "a human outline is stored"
    for row in human:
        assert row["epistemic_class"] == "interpretation"
        assert row["operator_id"] == "operator-1"
        assert row["session_id"] == "session-1"
        assert row["run_id"] is None
        assert row["provenance_id"] is None


def test_operator_outline_rejects_invalid_polygon(tmp_path: Path) -> None:
    """Invalid polygons are rejected."""
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    bad_outline = tmp_path / "bad.json"
    bad_outline.write_text(json.dumps({"polygon": [[1.0, 2.0]]}), encoding="utf-8")

    refused = _run(
        home,
        "rank",
        "--image",
        "piece-a",
        str(fragments[0]),
        "--image",
        "piece-b",
        str(fragments[2]),
        "--foreground-threshold",
        "1",
        "--code-version",
        "test-code",
        "--outline",
        f"piece-a={bad_outline}",
        "--operator-id",
        "operator-1",
        "--session-id",
        "session-1",
    )
    assert refused.returncode == 2
    assert "polygon" in refused.stderr.lower()


def test_outline_requires_operator_and_session(tmp_path: Path) -> None:
    """--outline without --operator-id and --session-id is refused."""
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    outline_path = tmp_path / "outline.json"
    _outline_file(outline_path, [[0.0, 0.0], [4.0, 0.0], [4.0, 4.0]])

    refused = _run(
        home,
        "rank",
        "--image",
        "piece-a",
        str(fragments[0]),
        "--image",
        "piece-b",
        str(fragments[2]),
        "--foreground-threshold",
        "1",
        "--code-version",
        "test-code",
        "--outline",
        f"piece-a={outline_path}",
    )
    assert refused.returncode == 2
    assert "operator-id" in refused.stderr


def test_commit_placement_revision_stores_earlier_status(tmp_path: Path) -> None:
    """commit_placement_revision stores the earlier assembly with a status event."""
    import uuid

    from prw.assemblies import (
        assembly_store_row,
        commit_placement_revision,
        placement_pose,
        revise_placement,
    )
    from prw.frames import CoordinateFrame
    from prw.identity import content_id
    from prw.provenance import AssemblyContent, Placement, Score
    from prw.store import init_project

    home = tmp_path / "home"
    home.mkdir()
    store = init_project(
        tmp_path / "project", home=home, env=_env(home), platform="linux"
    )
    try:
        fragment_id = uuid.uuid4()
        outline_id = uuid.uuid4()
        local_frame = CoordinateFrame.fragment_local_mm(
            owner_id=fragment_id,
            establishing_outline_revision_id=outline_id,
            polygon=((0.0, 0.0), (4.0, 0.0), (4.0, 4.0)),
        )
        page_frame = CoordinateFrame.page_global_mm(
            owner_id=content_id({"kind": "test-page"})
        )
        prov_id = uuid.uuid4()
        pose = placement_pose(
            from_frame=local_frame,
            to_frame=page_frame,
            rotation_radians=0.0,
            translation_x=1.0,
            translation_y=2.0,
            provenance_id=prov_id,
        )
        earlier = AssemblyContent.create(
            page_frame_id=page_frame.id,
            producer="machine",
            placements=(
                Placement(
                    fragment_id=fragment_id,
                    outline_revision_id=outline_id,
                    transform_id=pose.id,
                ),
            ),
            scores=(
                Score(
                    value=1.0,
                    run_id=uuid.uuid4(),
                    channel="physical",
                    hypothesis_type="assembly",
                ),
            ),
            provenance_id=prov_id,
            run_id=uuid.uuid4(),
        )
        moved, revision = revise_placement(
            earlier,
            {pose.id: pose},
            fragment_id=fragment_id,
            delta_x=0.5,
            delta_y=0.5,
            operator_id="operator-1",
            session_id="session-1",
        )
        # Store the earlier assembly row without a status event first,
        # reproducing the pre-fix state.
        store.insert("assembly_hypothesis", assembly_store_row(earlier))
        commit_placement_revision(
            store,
            earlier=earlier,
            revision=revision,
            pose=moved,
            recorded_at="2026-12-29T00:00:00Z",
            actor="operator-1",
        )
        events = _table_rows(store.root, "status_event")
        targets = {row["target_id"] for row in events}
        assert str(earlier.id) in targets, "the earlier assembly has a status event"
        assert str(revision.id) in targets, "the revision has a status event"
    finally:
        store.close()
