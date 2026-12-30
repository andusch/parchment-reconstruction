"""Rank sessions written into a project."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from prw.rank_project import write_review_session, write_source_images
from prw.review import PoolImage, RankRequest, ReviewSession, load_ranked_joins
from prw.schema import StoreError
from prw.store import init_project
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
        *extra,
    )


def test_rank_project_matches_stdout_and_reads_decisions_back(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    project = tmp_path / "project"
    init = _run(home, "project", "init", str(project))
    assert init.returncode == 0, init.stderr

    plain = _run(home, *_rank_args(fragments))
    stored = _run(
        home,
        *_rank_args(
            fragments,
            "--project",
            str(project),
            "--decision",
            "1=reject",
            "--decision",
            "2=accept",
        ),
    )
    assert plain.returncode == 0, plain.stderr
    assert stored.returncode == 0, stored.stderr
    assert stored.stdout == plain.stdout
    assert "No known sync folder detected" in stored.stderr
    printed = json.loads(plain.stdout)
    assert printed["hypothesis_count"] == 32
    assert "decision" not in plain.stdout
    join_ids = [str(item["id"]) for item in printed["joins"]]

    verified = _run(home, "project", "verify", str(project))
    assert verified.returncode == 0, verified.stderr
    report = json.loads(verified.stdout)
    assert report["ok"] is True
    assert report["problems"] == []
    assert report["schema_version"] == 4
    assert report["original_count"] == 2
    hashes = {
        "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (fragments[0], fragments[2])
    }
    stored_hashes = {
        "sha256:" + path.name
        for path in (project / "originals").iterdir()
        if path.is_file()
    }
    assert stored_hashes == hashes
    cited = {fragments[0].read_bytes(), fragments[2].read_bytes()}
    for digest in hashes:
        name = digest.removeprefix("sha256:")
        assert (project / "originals" / name).read_bytes() in cited

    info = _run(home, "project", "info", str(project))
    assert info.returncode == 0, info.stderr
    assert "decisions" not in json.loads(info.stdout)

    read_back = _run(home, "project", "info", str(project), "--decisions")
    assert read_back.returncode == 0, read_back.stderr
    loaded = json.loads(read_back.stdout)
    assert loaded["record"] == "ProjectInfo"
    assert len(loaded["join_ids"]) == 32
    assert set(join_ids) <= set(loaded["join_ids"])
    assert len(loaded["decisions"]) == 2
    assert loaded["decisions"][0]["decision"] == "reject"
    assert loaded["decisions"][0]["target_hypothesis_id"] == join_ids[0]
    assert loaded["decisions"][0]["actor"] == "local-operator"
    assert loaded["decisions"][1]["decision"] == "accept"
    assert loaded["decisions"][1]["target_hypothesis_id"] == join_ids[1]
    assert loaded["decisions"][1]["actor"] == "local-operator"

    again = _run(
        home,
        *_rank_args(fragments, "--project", str(project), "--decision", "3=defer"),
    )
    assert again.returncode == 0, again.stderr
    assert again.stdout == plain.stdout
    reread = json.loads(
        _run(home, "project", "info", str(project), "--decisions").stdout
    )
    assert [item["decision"] for item in reread["decisions"]] == [
        "reject",
        "accept",
        "defer",
    ]
    assert reread["decisions"][2]["target_hypothesis_id"] == join_ids[2]
    verified_again = json.loads(_run(home, "project", "verify", str(project)).stdout)
    assert verified_again["original_count"] == 2


def test_rank_decision_without_a_project_is_refused(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    refused = _run(home, *_rank_args(fragments, "--decision", "1=reject"))
    assert refused.returncode == 2
    assert refused.stdout == ""
    assert "--project" in refused.stderr


def test_rank_project_refuses_a_missing_directory(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    missing = _run(home, *_rank_args(fragments, "--project", str(tmp_path / "absent")))
    assert missing.returncode == 2
    assert missing.stdout == ""
    assert "not a directory" in missing.stderr


def test_rank_project_warns_inside_dropbox_and_does_not_refuse(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "Dropbox").mkdir(parents=True)
    (home / "AppData" / "Local").mkdir(parents=True)
    fragments = _leaf(tmp_path)
    project = home / "Dropbox" / "folio"
    init = _run(home, "project", "init", str(project))
    assert init.returncode == 0, init.stderr
    stored = _run(home, *_rank_args(fragments, "--project", str(project)))
    assert stored.returncode == 0, stored.stderr
    assert "This folder is inside Dropbox." in stored.stderr
    assert json.loads(stored.stdout)["record"] == "physical_join_order"
    verified = _run(home, "project", "verify", str(project))
    assert verified.returncode == 0, verified.stderr
    report = json.loads(verified.stdout)
    assert report["ok"] is True
    assert report["original_count"] == 2


_WINDOW = r"""
import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QPushButton

from prw.rank_project import read_decisions
from prw.store import open_project
from prw.synthetic_tear import generate_synthetic_leaf
from prw.syncroot import current_platform
from prw.workbench_qt import WorkbenchWindow


def buttons(window):
    return sorted(button.text() for button in window.findChildren(QPushButton))


def click(window, text):
    matches = [
        button
        for button in window.findChildren(QPushButton)
        if button.text() == text
    ]
    if len(matches) != 1:
        raise AssertionError(text)
    matches[0].click()


mode = sys.argv[1]
root = Path(sys.argv[2])
home = root / "home"
home.mkdir(parents=True)
(home / "AppData" / "Local").mkdir(parents=True)
os.environ["HOME"] = str(home)
os.environ["USERPROFILE"] = str(home)
os.environ["LOCALAPPDATA"] = str(home / "AppData" / "Local")
for name in ("PRW_SYNC_ROOTS", "OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
    os.environ.pop(name, None)

app = QApplication(["prw-rank-project"])
window = WorkbenchWindow()
out = {
    "buttons": buttons(window),
    "title": window.windowTitle(),
    "status": window.status_label.text(),
    "heading": window.list_heading.text(),
    "project_open": window._project is not None,
    "notice_hidden": window.project_label.isHidden(),
    "new_project": window.findChild(QAction, "newProjectAction") is not None,
    "open_project": window.findChild(QAction, "openProjectAction") is not None,
}
if mode == "default":
    print(json.dumps(out), flush=True)
    raise SystemExit(0)

generate_synthetic_leaf(
    root / "benchmarks",
    images_dir=root / "images",
    missing_fragment_percentage=0,
    edge_erosion=0,
    rotation=0,
    lighting_variation=0,
    random_seed=3,
    code_version="test-code",
)
fragments = sorted((root / "images").glob("fragment-*.tif"))
project = root / "project"
window.open_project_at(project, create=True)
out["notice_after_open"] = window.project_label.text()
out["notice_hidden_after_open"] = window.project_label.isHidden()
out["status_after_open"] = window.status_label.text()
window.add_pool_image("piece-a", fragments[0])
window.add_pool_image("piece-b", fragments[2])
window.set_parameters(
    foreground_threshold=1,
    pixels_per_mm=10,
    uncertainty=0.1,
    minimum_edge_length_mm=0,
    code_version="test-code",
)
window.show()
loop = QEventLoop()
window.settled.connect(loop.quit)
QTimer.singleShot(60000, loop.quit)
window.rank()
loop.exec()
out["status_after_rank"] = window.status_label.text()
click(window, "Reject hypothesis")
out["status_after_decision"] = window.status_label.text()
session = window._session
out["join_id"] = None if session is None else str(session.rows()[0].join_id)
window.close()
store = open_project(
    project,
    home=home,
    env=os.environ,
    platform=current_platform(),
)
decisions = read_decisions(store)
problems = store.verify()
store.close()
out["problems"] = list(problems)
out["decisions"] = [item.decision for item in decisions]
out["targets"] = [str(item.target_hypothesis_id) for item in decisions]
originals = project / "originals"
out["original_count"] = sum(1 for path in originals.iterdir() if path.is_file())
print(json.dumps(out), flush=True)
"""


def _window(tmp_path: Path, mode: str) -> dict[str, object]:
    driver = tmp_path / "drive_rank_project.py"
    driver.write_text(_WINDOW, encoding="utf-8")
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, str(driver), mode, str(tmp_path / "root")],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    loaded = json.loads(completed.stdout)
    if not isinstance(loaded, dict):
        raise AssertionError("The window report is a JSON object.")
    return loaded


def test_default_workbench_has_no_project_and_keeps_the_decision_labels(
    tmp_path: Path,
) -> None:
    report = _window(tmp_path, "default")
    assert report["project_open"] is False
    assert report["notice_hidden"] is True
    assert report["new_project"] is True
    assert report["open_project"] is True
    assert report["title"] == "Parchment Reconstruction Workbench — hypotheses"
    assert report["status"] == "Add images, then rank joins."
    assert report["heading"] == "Ranked join hypotheses"
    buttons = report["buttons"]
    assert isinstance(buttons, list)
    for label in ("Rank joins", "Reject hypothesis", "Keep as hypothesis", "Defer"):
        assert label in buttons


def test_workbench_writes_a_decision_when_a_project_is_open(tmp_path: Path) -> None:
    report = _window(tmp_path, "stored")
    assert report["status_after_open"] == "Add images, then rank joins."
    assert report["notice_hidden_after_open"] is False
    assert "No known sync folder detected" in str(report["notice_after_open"])
    assert report["status_after_rank"] == "Ranked hypotheses."
    assert (
        report["status_after_decision"]
        == "Recorded a validation decision. The other hypotheses stay."
    )
    assert report["problems"] == []
    assert report["decisions"] == ["reject"]
    assert report["targets"] == [report["join_id"]]
    assert report["original_count"] == 2


def _rank_request(fragments: list[Path]) -> RankRequest:
    return RankRequest(
        images=(
            PoolImage(label="piece-a", path=fragments[0]),
            PoolImage(label="piece-b", path=fragments[2]),
        ),
        foreground_threshold=1,
        pixels_per_mm=10,
        uncertainty=0.1,
        minimum_edge_length_mm=0,
        code_version="test-code",
        recorded_at="2026-12-20T12:00:00Z",
    )


def _ranked_session(fragments: list[Path]) -> ReviewSession:
    loaded = load_ranked_joins(_rank_request(fragments))
    assert isinstance(loaded, ReviewSession)
    return loaded


def test_rank_persist_refuses_a_checksum_mismatch(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    session = _ranked_session(fragments)
    store = init_project(tmp_path / "project", home=home, env={}, platform="linux")
    try:
        fragments[0].write_bytes(fragments[0].read_bytes() + b"\x00")
        with pytest.raises(StoreError, match="does not match a recorded source hash"):
            write_review_session(store, session, (fragments[0], fragments[2]))
        assert list((store.root / "originals").iterdir()) == []
        joins = store.connection.execute(
            'SELECT COUNT(*) FROM "join_hypothesis"'
        ).fetchone()
        assert joins is not None
        assert joins[0] == 0
    finally:
        store.close()


def test_rank_persist_refuses_a_missing_cited_source(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    session = _ranked_session(fragments)
    store = init_project(tmp_path / "project", home=home, env={}, platform="linux")
    try:
        missing = fragments[0]
        missing.unlink()
        with pytest.raises(StoreError, match="is not a cited source"):
            write_review_session(store, session, (missing, fragments[2]))
        assert list((store.root / "originals").iterdir()) == []
    finally:
        store.close()


def test_source_image_row_for_a_png_carries_its_media_type_and_dimensions(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    fragments = _leaf(tmp_path)
    session = _ranked_session(fragments)
    store = init_project(tmp_path / "project", home=home, env={}, platform="linux")
    try:
        write_review_session(store, session, (fragments[0], fragments[2]))
        image = Image.new("RGB", (11, 7), color=(200, 100, 50))
        png_path = tmp_path / "capture.png"
        image.save(png_path, format="PNG")
        write_source_images(store, session, [(png_path, "piece-a")])
        rows = store.list_rows("source_image")
        assert len(rows) == 1
        row = rows[0]
        assert row["media_type"] == "image/png"
        assert row["pixel_width"] == 11
        assert row["pixel_height"] == 7
        assert row["color_space"] == "RGB"
        payload = png_path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        assert row["content_hash"] == f"sha256:{digest}"
        assert row["byte_length"] == len(payload)
        assert row["storage_path"] == f"originals/{digest}"
        assert (store.root / "originals" / digest).read_bytes() == payload
        assert row["face"] == "unknown"
        assert row["group_scan"] is False
        assert row["protocol_version"] == "unknown"
    finally:
        store.close()
