"""Workbench Export dialog: hidden on launch, same use case as ``prw export``.

Synthetic fixtures only. Rank joins, Reject hypothesis, Keep as hypothesis,
and Defer stay on the joins dock. The review window does not export.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from prw.export import ExportRequest
from prw.worker.jobs import execute_export, params_from_export
from prw.worker_client import WorkerClient

_DEFAULT = """
import json
import os
import sys
import threading
from pathlib import Path

from PySide6.QtWidgets import QApplication, QPushButton

from prw.workbench_qt import WorkbenchWindow

app = QApplication(["prw-workbench-export-default"])
window = WorkbenchWindow()
window.show()
app.processEvents()
file_items = []
view_items = []
for action in window.menuBar().actions():
    menu = action.menu()
    if menu is None:
        continue
    title = menu.title().replace("&", "")
    names = [item.text() for item in menu.actions() if item.text()]
    if title == "File":
        file_items = names
    if title == "View":
        view_items = names
report = {
    "buttons": sorted(button.text() for button in window.findChildren(QPushButton)),
    "docks": [
        window.fragments_dock.windowTitle(),
        window.joins_dock.windowTitle(),
        window.inspector_dock.windowTitle(),
    ],
    "export_visible": window.export_dialog_visible(),
    "file_menu": file_items,
    "status": window.status_label.text(),
    "view_lists_export": "Export" in view_items,
}
print(json.dumps(report), flush=True)
sys.stdout.flush()
os._exit(0)
"""

_DIALOG = """
import json
import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from prw.synthetic_tear import generate_synthetic_leaf
from prw.workbench_qt import WorkbenchWindow

root = Path(sys.argv[1])
home = root / "home"
home.mkdir()
os.environ["HOME"] = str(home)
os.environ["USERPROFILE"] = str(home)
os.environ["LOCALAPPDATA"] = str(home / "AppData" / "Local")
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
found = sorted((root / "images").glob("fragment-*.tif"))
project = root / "project"
bundle = root / "bundle"
app = QApplication(["prw-workbench-export-dialog"])
window = WorkbenchWindow()
window.set_parameters(
    foreground_threshold=1,
    pixels_per_mm=10,
    uncertainty=0.1,
    minimum_edge_length_mm=0,
    code_version="test-code",
)
window.open_project_at(project, create=True)
window.add_pool_image("piece-a", found[0])
window.add_pool_image("piece-b", found[2])
window.show()
loop = QEventLoop()
window.settled.connect(loop.quit)
QTimer.singleShot(60000, loop.quit)
window.rank()
loop.exec()
ranked_status = window.status_label.text()
visible_before = window.export_dialog_visible()
window.open_export_dialog()
app.processEvents()
dialog = window._export_dialog
assert dialog is not None
include_starts = dialog.include_actors.isChecked()
include_label = dialog.include_actors.text()
dialog.include_actors.setChecked(True)
actor_sentence = dialog.actor_warning.text()
dialog.include_actors.setChecked(False)
actor_cleared = dialog.actor_warning.text()
dialog.destination.field.setText(str(bundle))
dialog.settled.connect(loop.quit)
dialog.list_files()
loop.exec()
listed_status = dialog.status.text()
file_lines = dialog.file_lines()
restriction = dialog.restriction.text()
coverage = dialog.coverage_line.text()
actor_line = dialog.actor_line.text()
label = dialog.label_line.text()
banner = dialog.banner.text()
thread_id = dialog.last_thread_id
ui_thread_id = threading.get_ident()
wrote_before_confirm = bundle.exists()
write_enabled = dialog.write_button.isEnabled()
dialog.write_bundle()
loop.exec()
written_status = dialog.status.text()
report = {
    "actor_cleared": actor_cleared,
    "actor_line": actor_line,
    "actor_sentence": actor_sentence,
    "banner": banner,
    "bundle_exists": (bundle / "bundle_manifest.json").is_file(),
    "buttons": sorted(
        button.text() for button in dialog.findChildren(QPushButton)
    ),
    "coverage": coverage,
    "export_visible": window.export_dialog_visible(),
    "file_lines": file_lines,
    "include_label": include_label,
    "include_starts": include_starts,
    "label": label,
    "ranked_status": ranked_status,
    "readme_banner": (bundle / "README").read_text(encoding="utf-8")
    if (bundle / "README").is_file()
    else "",
    "restriction": restriction,
    "sources_exist": (bundle / "sources").exists(),
    "status_after_write": written_status,
    "status_listed": listed_status,
    "thread_id": thread_id,
    "ui_thread_id": ui_thread_id,
    "visible_before": visible_before,
    "write_enabled_after_list": write_enabled,
    "wrote_before_confirm": wrote_before_confirm,
    "window_buttons": sorted(
        button.text()
        for button in window.findChildren(QPushButton)
        if button.text()
        in {
            "Rank joins",
            "Reject hypothesis",
            "Keep as hypothesis",
            "Defer",
        }
    ),
}
print(json.dumps(report), flush=True)
sys.stdout.flush()
os._exit(0)
"""


def _qt(script: str, *args: str) -> dict[str, object]:
    completed = subprocess.run(
        [sys.executable, "-c", script, *args],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    loaded = json.loads(completed.stdout)
    assert isinstance(loaded, dict)
    return loaded


def test_default_launch_hides_the_export_dialog() -> None:
    report = _qt(_DEFAULT)
    assert report["export_visible"] is False
    assert report["file_menu"] == ["New project", "Open project"]
    assert report["view_lists_export"] is True
    assert report["docks"] == ["Fragments", "Ranked joins", "Inspector"]
    assert report["status"] == "Add images, then rank joins."
    buttons = report["buttons"]
    assert isinstance(buttons, list)
    assert "Rank joins" in buttons
    assert "Reject hypothesis" in buttons
    assert "Keep as hypothesis" in buttons
    assert "Defer" in buttons
    assert "List files" not in buttons
    assert "Write bundle" not in buttons


def test_export_dialog_lists_then_writes_off_the_ui_thread(tmp_path: Path) -> None:
    report = _qt(_DIALOG, str(tmp_path))
    assert report["visible_before"] is False
    assert report["export_visible"] is True
    assert report["ranked_status"] == "Ranked hypotheses."
    assert report["include_starts"] is False
    assert report["include_label"] == "Include actor strings"
    assert report["actor_sentence"] == "This bundle will include actor strings."
    assert report["actor_cleared"] == ""
    assert report["wrote_before_confirm"] is False
    assert report["write_enabled_after_list"] is True
    assert report["status_listed"] == (
        "The dry-run list is ready. Confirm before writing."
    )
    assert report["restriction"] == "No restriction note is stored."
    assert report["coverage"] == "Coverage: every hypothesis."
    assert report["actor_line"] == "actor_strings: omitted"
    assert report["label"] == "non-auditable"
    assert report["banner"] == "Every join is a hypothesis. Rank 1 is not a mate."
    lines = report["file_lines"]
    assert isinstance(lines, list)
    assert lines
    assert any(str(line).startswith("bundle_manifest.json") for line in lines)
    assert any("sha256:" in str(line) for line in lines)
    assert report["thread_id"] not in {0, report["ui_thread_id"]}
    assert report["status_after_write"] == "The bundle was written."
    assert report["bundle_exists"] is True
    assert report["sources_exist"] is False
    readme = report["readme_banner"]
    assert isinstance(readme, str)
    assert "Every join is a hypothesis. Rank 1 is not a mate." in readme
    assert report["window_buttons"] == [
        "Defer",
        "Keep as hypothesis",
        "Rank joins",
        "Reject hypothesis",
    ]


def test_worker_export_job_matches_the_headless_use_case(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["LOCALAPPDATA"] = str(home / "AppData" / "Local")
    for name in (
        "PRW_SYNC_ROOTS",
        "OneDrive",
        "OneDriveConsumer",
        "OneDriveCommercial",
    ):
        env.pop(name, None)
    from prw.synthetic_tear import generate_synthetic_leaf

    generate_synthetic_leaf(
        tmp_path / "benchmarks",
        images_dir=tmp_path / "images",
        missing_fragment_percentage=0,
        edge_erosion=0,
        rotation=0,
        lighting_variation=0,
        random_seed=3,
        code_version="test-code",
    )
    found = sorted((tmp_path / "images").glob("fragment-*.tif"))
    project = tmp_path / "project"
    init = subprocess.run(
        [sys.executable, "-m", "prw.cli", "project", "init", str(project)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert init.returncode == 0, init.stderr
    ranked = subprocess.run(
        [
            sys.executable,
            "-m",
            "prw.cli",
            "rank",
            "--image",
            "piece-a",
            str(found[0]),
            "--image",
            "piece-b",
            str(found[2]),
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
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert ranked.returncode == 0, ranked.stderr
    out = tmp_path / "bundle"
    request = ExportRequest(project=project, out=out, dry_run=True)
    params = params_from_export(request)
    direct = execute_export(params)
    worker = WorkerClient().run_export(params, timeout=60)
    assert direct.event == "result"
    assert worker.event == "result"
    assert direct.view is not None
    assert worker.view is not None
    assert direct.view["files"] == worker.view["files"]
    assert worker.view["banner"] == "Every join is a hypothesis. Rank 1 is not a mate."
    assert worker.view["actor_strings"] == "omitted"
    assert worker.view["label"] == "non-auditable"
    assert not out.exists()
