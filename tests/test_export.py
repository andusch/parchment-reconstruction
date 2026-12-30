"""Metadata-only and audit export of a synthetic project."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

from prw.identity import hash_value
from prw.ingest import content_hash_id
from prw.reconstruction_log import commit_working_reconstruction
from prw.reconstructions import WorkingReconstruction
from prw.review import LOCAL_OPERATOR
from prw.store import open_project
from prw.synthetic_tear import generate_synthetic_leaf
from prw.validation import HYPOTHESIS_BANNER

_SYNC_NAMES = (
    "PRW_SYNC_ROOTS",
    "OneDrive",
    "OneDriveConsumer",
    "OneDriveCommercial",
)
_LAYOUT = (
    "bundle_manifest.json",
    "README",
    "records/source_image.jsonl",
    "records/coordinate_frame.jsonl",
    "records/page_frame.jsonl",
    "records/calibration_observation.jsonl",
    "records/calibration_transform.jsonl",
    "records/fragment.jsonl",
    "records/fragment_outline_revision.jsonl",
    "records/edge_arc.jsonl",
    "records/rigid_transform.jsonl",
    "records/join_hypothesis.jsonl",
    "records/assembly_hypothesis.jsonl",
    "records/reading_hypothesis.jsonl",
    "records/grapheme_hypothesis.jsonl",
    "records/text_line_hypothesis.jsonl",
    "records/text_line_order.jsonl",
    "records/screening_event.jsonl",
    "records/working_reconstruction.jsonl",
    "records/gap_region.jsonl",
    "records/scholarly_restoration.jsonl",
    "records/status_event.jsonl",
    "records/validation_decision.jsonl",
    "records/protocol_exception.jsonl",
    "records/integrity_failure.jsonl",
    "runs/envelopes.jsonl",
    "runs/algorithm_run.jsonl",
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


def _rank_args(fragments: list[Path], project: Path) -> tuple[str, ...]:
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
        "--project",
        str(project),
        "--decision",
        "1=reject",
    )


def _project(tmp_path: Path) -> tuple[Path, Path, list[Path]]:
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    project = tmp_path / "project"
    init = _run(home, "project", "init", str(project))
    assert init.returncode == 0, init.stderr
    ranked = _run(home, *_rank_args(fragments, project))
    assert ranked.returncode == 0, ranked.stderr
    _store_source_and_reconstruction(home, project, fragments[0])
    return home, project, fragments


def _store_source_and_reconstruction(home: Path, project: Path, source: Path) -> None:
    store = open_project(project, home=home, env=_env(home), platform="linux")
    try:
        data = source.read_bytes()
        digest = hash_value(data)
        fragments = store.list_rows("fragment")
        assert fragments
        fragment_id = str(fragments[0]["id"])
        store.store_original(data)
        # rank --project now writes source_image rows itself. Only insert
        # one when the rank did not already store this content hash.
        if store.fetch("source_image", str(content_hash_id(digest))) is None:
            store.insert(
                "source_image",
                {
                    "id": str(content_hash_id(digest)),
                    "content_hash": digest,
                    "byte_length": len(data),
                    "media_type": "image/tiff",
                    "pixel_width": 8,
                    "pixel_height": 8,
                    "fragment_id": fragment_id,
                    "face": "unknown",
                    "group_scan": False,
                    "color_space": "gray",
                    "protocol_version": "synthetic",
                    "storage_path": f"originals/{digest.removeprefix('sha256:')}",
                },
            )
        assemblies = store.list_rows("assembly_hypothesis")
        assembly_id = (
            uuid.UUID(str(assemblies[0]["id"]))
            if assemblies
            else uuid.UUID("00000000-0000-4000-8000-000000000099")
        )
        if not assemblies:
            store.insert(
                "assembly_hypothesis",
                {
                    "id": str(assembly_id),
                    "page_frame_id": str(uuid.uuid4()),
                    "join_ids": [],
                    "placements": [],
                    "unplaced_fragment_ids": [],
                    "producer": "human",
                    "scores": [
                        {
                            "value": 1.0,
                            "run_id": str(uuid.uuid4()),
                            "channel": "physical",
                            "hypothesis_type": "assembly",
                        }
                    ],
                },
            )
            store.insert(
                "status_event",
                {
                    "id": str(uuid.uuid4()),
                    "target_id": str(assembly_id),
                    "status": "proposed",
                    "recorded_at": "2026-12-20T00:00:00Z",
                    "actor": LOCAL_OPERATOR,
                },
            )
        reconstruction = WorkingReconstruction.create(
            name="fol-12 trial B",
            assembly_id=assembly_id,
            chosen_reading_ids=None,
            operator_id=LOCAL_OPERATOR,
            session_id="session-export",
            supersedes_id=None,
            created_at="2026-12-20T00:00:00Z",
        )
        commit_working_reconstruction(store, reconstruction, actor=LOCAL_OPERATOR)
        store.append_restriction_note("Museum loan. Do not circulate.")
    finally:
        store.close()


def _jsonl(path: Path) -> list[dict[str, object]]:
    text = path.read_text(encoding="utf-8")
    if text == "":
        return []
    rows = []
    for line in text.splitlines():
        loaded = json.loads(line)
        assert isinstance(loaded, dict)
        rows.append(loaded)
    return rows


def test_dry_run_lists_hashes_and_writes_nothing(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    out = tmp_path / "bundle"
    dry = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--dry-run",
    )
    assert dry.returncode == 0, dry.stderr
    payload = json.loads(dry.stdout)
    assert payload["record"] == "Export"
    assert payload["dry_run"] is True
    assert payload["written"] is False
    assert payload["export_type"] == "metadata-only"
    assert payload["label"] == "non-auditable"
    assert payload["actor_strings"] == "omitted"
    assert payload["restriction_note"] == "Museum loan. Do not circulate."
    assert payload["banner"] == HYPOTHESIS_BANNER
    assert payload["coverage"]["mode"] == "all"
    assert payload["editorial_convention"] == "leiden"
    assert [item["path"] for item in payload["files"]] == list(_LAYOUT)
    assert not out.exists()
    assert not (project / "exports" / "bundle_manifest.json").exists()
    for item in payload["files"]:
        assert item["sha256"].startswith("sha256:")
        assert isinstance(item["byte_count"], int)


def test_write_prints_the_same_list_then_writes(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    out = tmp_path / "bundle"
    dry = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--dry-run",
    )
    written = _run(home, "export", "--project", str(project), "--out", str(out))
    assert dry.returncode == 0, dry.stderr
    assert written.returncode == 0, written.stderr
    dry_payload = json.loads(dry.stdout)
    write_payload = json.loads(written.stdout)
    assert write_payload["written"] is True
    assert write_payload["files"] == dry_payload["files"]
    assert (out / "sources").exists() is False
    for item in write_payload["files"]:
        path = out / item["path"]
        data = path.read_bytes()
        assert len(data) == item["byte_count"]
        assert hash_value(data) == item["sha256"]
    readme = (out / "README").read_text(encoding="utf-8")
    assert HYPOTHESIS_BANNER in readme
    assert "non-auditable" in readme
    assert "actor_strings: omitted" in readme
    assert "Museum loan. Do not circulate." in readme
    assert "every hypothesis" in readme
    assert "Working reconstruction (hypothesis): fol-12 trial B" in readme
    assert "Q-SCI-15" in readme
    manifest = json.loads((out / "bundle_manifest.json").read_text(encoding="utf-8"))
    assert manifest["label"] == "non-auditable"
    assert manifest["actor_strings"] == "omitted"
    assert manifest["editorial_convention"] == "leiden"
    assert manifest["row_counts"]["gap_region"] == 0
    assert manifest["row_counts"]["scholarly_restoration"] == 0
    assert (out / "records" / "gap_region.jsonl").read_bytes() == b""
    assert (out / "records" / "scholarly_restoration.jsonl").read_bytes() == b""
    sources = _jsonl(out / "records" / "source_image.jsonl")
    assert sources
    assert str(sources[0]["content_hash"]).startswith("sha256:")
    joins = _jsonl(out / "records" / "join_hypothesis.jsonl")
    assert len(joins) == 32
    assert joins[0]["epistemic_class"] == "hypothesis"
    assert joins[0]["producer"] == "machine"
    scores = joins[0]["scores"]
    assert isinstance(scores, list) and scores
    score = scores[0]
    assert isinstance(score, dict)
    assert score["channel"] == "physical"
    assert score["hypothesis_type"] == "join"
    assert "run_id" in score
    events = _jsonl(out / "records" / "status_event.jsonl")
    assert events
    assert "actor" not in events[0]
    decisions = _jsonl(out / "records" / "validation_decision.jsonl")
    assert decisions
    assert "actor" not in decisions[0]
    reconstructions = _jsonl(out / "records" / "working_reconstruction.jsonl")
    assert reconstructions[0]["label"] == (
        "Working reconstruction (hypothesis): fol-12 trial B"
    )
    assert reconstructions[0]["assembly_status"] == "proposed"
    assert "operator_id" not in reconstructions[0]
    assert "session_id" not in reconstructions[0]
    stored = open_project(project, home=home, env=_env(home), platform="linux")
    try:
        decision = stored.list_rows("validation_decision")[0]
        assert decision["actor"] == LOCAL_OPERATOR
    finally:
        stored.close()


def test_missing_restriction_note_is_stated(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    project = tmp_path / "project"
    init = _run(home, "project", "init", str(project))
    assert init.returncode == 0, init.stderr
    ranked = _run(home, *_rank_args(fragments, project))
    assert ranked.returncode == 0, ranked.stderr
    out = tmp_path / "bundle-no-note"
    dry = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--dry-run",
    )
    assert dry.returncode == 0, dry.stderr
    payload = json.loads(dry.stdout)
    assert payload["restriction_note"] == "No restriction note is stored."
    assert payload["restriction_note_stored"] is False
    assert not out.exists()


def test_include_actor_strings_copies_stored_values(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    out = tmp_path / "bundle-actors"
    written = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--include-actor-strings",
    )
    assert written.returncode == 0, written.stderr
    payload = json.loads(written.stdout)
    assert payload["actor_strings"] == "included"
    events = _jsonl(out / "records" / "status_event.jsonl")
    assert any(event["actor"] == LOCAL_OPERATOR for event in events)
    decisions = _jsonl(out / "records" / "validation_decision.jsonl")
    assert decisions[0]["actor"] == LOCAL_OPERATOR
    reconstructions = _jsonl(out / "records" / "working_reconstruction.jsonl")
    assert reconstructions[0]["operator_id"] == LOCAL_OPERATOR
    readme = (out / "README").read_text(encoding="utf-8")
    assert "actor_strings: included" in readme


def test_top_n_cuts_one_type_and_keeps_the_others(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    out = tmp_path / "bundle-top"
    written = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--coverage",
        "top-n",
        "--hypothesis-type",
        "join",
        "--channel",
        "physical",
        "--top-n",
        "5",
    )
    assert written.returncode == 0, written.stderr
    payload = json.loads(written.stdout)
    coverage = payload["coverage"]
    assert coverage["mode"] == "top-n"
    assert coverage["hypothesis_type"] == "join"
    assert coverage["channel"] == "physical"
    assert coverage["top_n"] == 5
    assert coverage["other_hypothesis_types"] == "complete"
    assert coverage["cross_type_total_order"] is False
    joins = _jsonl(out / "records" / "join_hypothesis.jsonl")
    assert len(joins) == 5
    assemblies = _jsonl(out / "records" / "assembly_hypothesis.jsonl")
    assert len(assemblies) == payload["row_counts"]["assembly_hypothesis"]
    readme = (out / "README").read_text(encoding="utf-8")
    assert "top-5 join hypotheses on the physical channel" in readme
    assert "other hypothesis types stay complete" in readme


def test_refuses_nonempty_and_incomplete_top_n(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    missing = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(tmp_path / "cut"),
        "--coverage",
        "top-n",
    )
    assert missing.returncode == 2
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("stay", encoding="utf-8")
    nonempty = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(occupied),
    )
    assert nonempty.returncode == 2
    assert "not empty" in nonempty.stderr
    assert (occupied / "keep.txt").read_text(encoding="utf-8") == "stay"


def test_sync_warning_does_not_refuse_export(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    dropbox = home / "Dropbox"
    dropbox.mkdir()
    out = dropbox / "bundle"
    written = _run(home, "export", "--project", str(project), "--out", str(out))
    assert written.returncode == 0, written.stderr
    assert "Dropbox" in written.stderr
    assert (out / "bundle_manifest.json").is_file()


def test_export_help_names_the_flags() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "prw.cli", "export", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0
    for flag in (
        "--project",
        "--out",
        "--type",
        "--coverage",
        "--hypothesis-type",
        "--channel",
        "--top-n",
        "--include-actor-strings",
        "--dry-run",
    ):
        assert flag in completed.stdout


def _original_names(project: Path) -> list[str]:
    names = sorted(
        path.name for path in (project / "originals").iterdir() if path.is_file()
    )
    assert names
    return names


def test_audit_copies_master_bytes_and_records_hashes(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    out = tmp_path / "audit-bundle"
    dry = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--type",
        "audit",
        "--dry-run",
    )
    written = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--type",
        "audit",
    )
    assert dry.returncode == 0, dry.stderr
    assert written.returncode == 0, written.stderr
    dry_payload = json.loads(dry.stdout)
    write_payload = json.loads(written.stdout)
    names = _original_names(project)
    source_paths = [f"sources/{name}" for name in names]
    assert dry_payload["dry_run"] is True
    assert dry_payload["written"] is False
    assert dry_payload["export_type"] == "audit"
    assert dry_payload["label"] == "audit"
    assert dry_payload["actor_strings"] == "omitted"
    assert dry_payload["restriction_note"] == "Museum loan. Do not circulate."
    assert dry_payload["banner"] == HYPOTHESIS_BANNER
    assert dry_payload["coverage"]["mode"] == "all"
    assert [item["path"] for item in dry_payload["files"]] == [
        *_LAYOUT,
        *source_paths,
    ]
    assert write_payload["written"] is True
    assert write_payload["files"] == dry_payload["files"]
    assert (out / "sources").is_dir()
    for name in names:
        original = (project / "originals" / name).read_bytes()
        copied = (out / "sources" / name).read_bytes()
        assert copied == original
        digest = hash_value(copied)
        assert digest == f"sha256:{name}"
        listed = next(
            item for item in write_payload["files"] if item["path"] == f"sources/{name}"
        )
        assert listed["sha256"] == digest
        assert listed["byte_count"] == len(copied)
    for item in write_payload["files"]:
        path = out / item["path"]
        data = path.read_bytes()
        assert len(data) == item["byte_count"]
        assert hash_value(data) == item["sha256"]
    readme = (out / "README").read_text(encoding="utf-8")
    assert HYPOTHESIS_BANNER in readme
    assert "audit export" in readme
    assert "non-auditable" not in readme
    assert "actor_strings: omitted" in readme
    assert "Museum loan. Do not circulate." in readme
    assert "every hypothesis" in readme
    manifest = json.loads((out / "bundle_manifest.json").read_text(encoding="utf-8"))
    assert manifest["export_type"] == "audit"
    assert manifest["label"] == "audit"
    sources = _jsonl(out / "records" / "source_image.jsonl")
    assert sources
    assert str(sources[0]["content_hash"]).startswith("sha256:")
    events = _jsonl(out / "records" / "status_event.jsonl")
    assert events
    assert "actor" not in events[0]


def test_metadata_only_still_writes_no_sources(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    out = tmp_path / "metadata-bundle"
    written = _run(home, "export", "--project", str(project), "--out", str(out))
    assert written.returncode == 0, written.stderr
    payload = json.loads(written.stdout)
    assert payload["export_type"] == "metadata-only"
    assert payload["label"] == "non-auditable"
    assert (out / "sources").exists() is False
    assert all(
        not str(item["path"]).startswith("sources/") for item in payload["files"]
    )


def test_audit_fails_when_a_cited_original_is_missing(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    names = _original_names(project)
    missing = project / "originals" / names[0]
    missing.unlink()
    out = tmp_path / "audit-missing"
    failed = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--type",
        "audit",
    )
    assert failed.returncode == 2
    assert "cited original is missing" in failed.stderr
    assert not out.exists()
    metadata = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(tmp_path / "metadata-missing"),
    )
    assert metadata.returncode == 0, metadata.stderr
    assert json.loads(metadata.stdout)["label"] == "non-auditable"


def test_audit_fails_when_a_cited_original_fails_its_checksum(
    tmp_path: Path,
) -> None:
    home, project, _fragments = _project(tmp_path)
    names = _original_names(project)
    target = project / "originals" / names[0]
    target.write_bytes(target.read_bytes() + b"corrupt")
    out = tmp_path / "audit-corrupt"
    failed = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--type",
        "audit",
    )
    assert failed.returncode == 2
    assert "checksum" in failed.stderr
    assert not out.exists()


def test_audit_keeps_coverage_actors_and_sync_warning(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    dropbox = home / "Dropbox"
    dropbox.mkdir()
    out = dropbox / "audit-bundle"
    written = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--type",
        "audit",
        "--coverage",
        "top-n",
        "--hypothesis-type",
        "join",
        "--channel",
        "physical",
        "--top-n",
        "5",
        "--include-actor-strings",
    )
    assert written.returncode == 0, written.stderr
    assert "Dropbox" in written.stderr
    payload = json.loads(written.stdout)
    assert payload["export_type"] == "audit"
    assert payload["actor_strings"] == "included"
    assert payload["coverage"]["mode"] == "top-n"
    joins = _jsonl(out / "records" / "join_hypothesis.jsonl")
    assert len(joins) == 5
    decisions = _jsonl(out / "records" / "validation_decision.jsonl")
    assert decisions[0]["actor"] == LOCAL_OPERATOR
    assert (out / "sources").is_dir()
    readme = (out / "README").read_text(encoding="utf-8")
    assert "top-5 join hypotheses on the physical channel" in readme
    assert "actor_strings: included" in readme


def test_export_verify_matches_a_written_metadata_bundle(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    out = tmp_path / "bundle"
    written = _run(home, "export", "--project", str(project), "--out", str(out))
    assert written.returncode == 0, written.stderr
    verified = _run(home, "export-verify", str(out))
    assert verified.returncode == 0, verified.stderr
    payload = json.loads(verified.stdout)
    assert payload["record"] == "ExportVerify"
    assert payload["ok"] is True
    assert payload["export_type"] == "metadata-only"
    assert payload["label"] == "non-auditable"
    assert payload["banner"] == HYPOTHESIS_BANNER
    assert payload["problems"] == []
    assert payload["restriction_note"] == "Museum loan. Do not circulate."
    listed = {item["path"] for item in payload["files"]}
    assert listed == set(_LAYOUT) - {"bundle_manifest.json"}
    assert all(item["match"] is True for item in payload["files"])
    assert all(item["sha256"].startswith("sha256:") for item in payload["files"])
    assert "bundle_manifest.json" not in listed


def test_export_verify_matches_a_written_audit_bundle(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    out = tmp_path / "audit-bundle"
    written = _run(
        home,
        "export",
        "--project",
        str(project),
        "--out",
        str(out),
        "--type",
        "audit",
    )
    assert written.returncode == 0, written.stderr
    verified = _run(home, "export-verify", str(out))
    assert verified.returncode == 0, verified.stderr
    payload = json.loads(verified.stdout)
    assert payload["ok"] is True
    assert payload["export_type"] == "audit"
    assert payload["label"] == "audit"
    names = _original_names(project)
    for name in names:
        item = next(row for row in payload["files"] if row["path"] == f"sources/{name}")
        assert item["match"] is True
        assert item["sha256"] == f"sha256:{name}"


def test_export_verify_names_a_hash_mismatch(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    out = tmp_path / "bundle"
    written = _run(home, "export", "--project", str(project), "--out", str(out))
    assert written.returncode == 0, written.stderr
    readme = out / "README"
    readme.write_bytes(readme.read_bytes() + b"tampered\n")
    verified = _run(home, "export-verify", str(out))
    assert verified.returncode == 1
    payload = json.loads(verified.stdout)
    assert payload["ok"] is False
    assert "Hash mismatch: README" in payload["problems"]
    assert "README" in verified.stderr
    item = next(row for row in payload["files"] if row["path"] == "README")
    assert item["match"] is False
    assert item["sha256"] != item["recorded_sha256"]


def test_export_verify_names_a_missing_listed_file(tmp_path: Path) -> None:
    home, project, _fragments = _project(tmp_path)
    out = tmp_path / "bundle"
    written = _run(home, "export", "--project", str(project), "--out", str(out))
    assert written.returncode == 0, written.stderr
    (out / "records" / "gap_region.jsonl").unlink()
    verified = _run(home, "export-verify", str(out))
    assert verified.returncode == 1
    payload = json.loads(verified.stdout)
    assert payload["ok"] is False
    assert "Listed file is missing: records/gap_region.jsonl" in payload["problems"]
    assert "records/gap_region.jsonl" in verified.stderr


def test_export_verify_refuses_a_missing_bundle(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    missing = _run(home, "export-verify", str(tmp_path / "no-bundle"))
    assert missing.returncode == 2
    assert missing.stdout == ""
    assert "not a directory" in missing.stderr


def test_export_verify_help_names_the_bundle() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "prw.cli", "export-verify", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0
    assert "bundle" in completed.stdout
    assert "bundle_manifest.json" in completed.stdout
