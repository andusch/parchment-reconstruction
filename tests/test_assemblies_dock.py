"""Assemblies dock: hidden by default, ranked hypotheses, page frame.

Synthetic fixtures only. Accept, reject, and defer stay on the joins dock.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

from prw.assembly_run import (
    AssemblyRequest,
    ordered_assemblies,
    page_frame_for_request,
    run_assembly,
)
from prw.assembly_search import AssemblySearch
from prw.assembly_view import (
    ASSEMBLY_REMINDER,
    PAGE_PRIOR,
    AssemblyRow,
    PageBounds,
    PagePlacement,
    detail_text,
    rows_from_view,
    view_from_rows,
)
from prw.synthetic_tear import generate_synthetic_leaf
from prw.worker.jobs import (
    assembly_request_from_params,
    execute_assemble,
    params_from_assembly,
)
from prw.worker_client import WorkerClient

_RECORDED_CODE = "test-code"


def _row() -> AssemblyRow:
    return AssemblyRow(
        rank=1,
        assembly_id=uuid.uuid4(),
        score=1.5,
        epistemic_class="hypothesis",
        channel="physical",
        hypothesis_type="assembly",
        producer="machine",
        join_ids=(uuid.uuid4(),),
        unplaced_labels=("piece-c",),
        placements=(
            PagePlacement(
                fragment_id=uuid.uuid4(),
                label="piece-a",
                polygon=((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)),
            ),
        ),
    )


def test_rank_1_is_an_assembly_hypothesis_and_not_the_page() -> None:
    row = _row()
    line = row.line()
    assert line.startswith("Rank 1 assembly hypothesis")
    assert "the page" not in line
    assert "producer machine" in line
    assert "physical score" in line
    page = PageBounds(
        min_width_mm=0,
        max_width_mm=1000,
        min_height_mm=0,
        max_height_mm=1000,
    )
    detail = detail_text(row, page)
    assert ASSEMBLY_REMINDER in detail
    assert "page_global_mm" in detail
    assert PAGE_PRIOR in detail
    assert "piece-c" in detail
    assert "Unplaced fragments" in detail
    assert "Contained join hypotheses" in detail
    again = rows_from_view(view_from_rows((row,), page))
    assert again[0].line() == line
    broken = view_from_rows((row,), page)
    broken["rows"][0]["epistemic_class"] = "observed"
    try:
        rows_from_view(broken)
    except ValueError as exc:
        assert "hypothesis" in str(exc)
    else:
        raise AssertionError("an observed assembly row was accepted")


def _pair(tmp_path: Path) -> tuple[Path, Path]:
    generate_synthetic_leaf(
        tmp_path / "benchmarks",
        images_dir=tmp_path / "images",
        missing_fragment_percentage=0,
        edge_erosion=0,
        rotation=0,
        lighting_variation=0,
        random_seed=3,
        code_version=_RECORDED_CODE,
    )
    found = sorted((tmp_path / "images").glob("fragment-*.tif"))
    assert len(found) >= 3
    return found[0], found[2]


def _request(paths: tuple[Path, Path]) -> AssemblyRequest:
    return AssemblyRequest(
        images=((paths[0], "piece-a"), (paths[1], "piece-b")),
        refuse_message="A BenchmarkLabel join file is not an assembly-search path.",
        foreground_threshold=1,
        code_version=_RECORDED_CODE,
        pixels_per_mm=10,
        uncertainty=0.1,
        claimed_ppi=None,
        minimum_edge_length_mm=6,
        enclosed_background_treatment=None,
        border_mount_treatment=None,
        n=2,
        translation_tolerance_mm=1,
        rotation_tolerance_radians=1,
        min_width_mm=0,
        max_width_mm=1000,
        min_height_mm=0,
        max_height_mm=1000,
    )


def test_execute_assemble_ranks_hypotheses_in_page_global_mm(tmp_path: Path) -> None:
    request = assembly_request_from_params(
        params_from_assembly(_request(_pair(tmp_path)))
    )
    job = execute_assemble(params_from_assembly(request))
    assert job.event == "result"
    assert job.rows
    assert job.page is not None
    framed = page_frame_for_request(request)
    assert framed is not None
    outcome = run_assembly(request)
    assert isinstance(outcome.search, AssemblySearch)
    ordered = ordered_assemblies(
        outcome.search.assemblies,
        (outcome.search.run,),
        outcome.search.proposed,
    )
    assert tuple(row.assembly_id for row in job.rows) == tuple(
        item.id for item in ordered
    )
    for row in job.rows:
        assert row.line().startswith(f"Rank {row.rank} assembly hypothesis")
        assert "the page" not in row.line()
        assert row.epistemic_class == "hypothesis"
        assert row.channel == "physical"
    assert job.rows[0].placements
    assert all(len(item.polygon) >= 3 for item in job.rows[0].placements)
    detail = detail_text(job.rows[0], job.page)
    assert "page_global_mm" in detail
    assert "Unplaced fragments" in detail
    assert "Contained join hypotheses" in detail


def test_worker_assemble_matches_the_in_process_ids(tmp_path: Path) -> None:
    params = params_from_assembly(_request(_pair(tmp_path)))
    local = execute_assemble(params)
    remote = WorkerClient().run_assemble(params)
    assert remote.event == "result"
    assert remote.assembly_ids() == local.assembly_ids()
    assert tuple(row.line() for row in remote.rows) == tuple(
        row.line() for row in local.rows
    )


_OFFSCREEN = r"""
import json
import os
import sys
import threading
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from prw.synthetic_tear import generate_synthetic_leaf
from prw.workbench_qt import WorkbenchWindow


def lines(dock):
    return [dock.hypotheses.item(i).text() for i in range(dock.hypotheses.count())]


root = Path(sys.argv[1])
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
app = QApplication(["prw-assemblies-dock"])
window = WorkbenchWindow()
window.add_pool_image("piece-a", found[0])
window.add_pool_image("piece-b", found[2])
window.set_parameters(
    foreground_threshold=1,
    pixels_per_mm=10,
    uncertainty=0.1,
    minimum_edge_length_mm=6,
    code_version="test-code",
)
window.show()
app.processEvents()
visible_before = window.assemblies_dock.isVisible()
window.assemblies_dock.set_search(
    pixels_per_mm=10,
    uncertainty=0.1,
    min_width_mm=0,
    max_width_mm=1000,
    min_height_mm=0,
    max_height_mm=1000,
    n=2,
)
listed = False
for action in window.menuBar().actions():
    menu = action.menu()
    if menu is not None and menu.title().replace("&", "") == "View":
        listed = any(item.text() == "Assemblies" for item in menu.actions())
window.assemblies_dock.toggleViewAction().trigger()
loop = QEventLoop()
window.assemblies_dock.settled.connect(loop.quit)
QTimer.singleShot(120000, loop.quit)
window.assemblies_dock.search()
loop.exec()
page = window.canvas.page_frame()
window.canvas.home_view()
app.processEvents()
before = window.canvas.grab().toImage()
window.canvas.set_layer_visible("assemblies", False)
app.processEvents()
after = window.canvas.grab().toImage()
changed = 0
for y_coord in range(min(before.height(), after.height())):
    for x_coord in range(min(before.width(), after.width())):
        if before.pixel(x_coord, y_coord) != after.pixel(x_coord, y_coord):
            changed += 1
buttons = sorted(button.text() for button in window.findChildren(QPushButton))
shown = lines(window.assemblies_dock)
report = {
    "buttons": buttons,
    "changed": changed,
    "detail": window.assemblies_dock.detail.text(),
    "docks_visible": [
        window.fragments_dock.isVisible(),
        window.joins_dock.isVisible(),
        window.inspector_dock.isVisible(),
    ],
    "frame": None if page is None else page.frame,
    "heading": window.assemblies_dock.list_heading.text(),
    "lines": shown,
    "listed": listed,
    "placements": 0 if page is None else len(page.placements),
    "prior": window.assemblies_dock.prior.text(),
    "reminder": window.assemblies_dock.reminder.text(),
    "status": window.assemblies_dock.status.text(),
    "thread_id": window.assemblies_dock.last_thread_id,
    "ui_thread_id": threading.get_ident(),
    "visible_after": window.assemblies_dock.isVisible(),
    "visible_before": visible_before,
    "window_reminder": window.hypothesis_label.text(),
    "window_status": window.status_label.text(),
}
print(json.dumps(report), flush=True)
sys.stdout.flush()
os._exit(0)
"""


def test_assemblies_dock_is_hidden_and_draws_page_global_mm(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", _OFFSCREEN, str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["visible_before"] is False
    assert report["listed"] is True
    assert report["visible_after"] is True
    assert report["docks_visible"] == [True, True, True]
    assert report["window_status"] == "Add images, then rank joins."
    assert report["window_reminder"] == (
        "Every join is a hypothesis. Rank 1 is not a mate."
    )
    for label in (
        "Rank joins",
        "Reject hypothesis",
        "Keep as hypothesis",
        "Defer",
        "Search assemblies",
    ):
        assert label in report["buttons"]
    assert report["reminder"] == "Assembly hypothesis. Rank 1 is not the page."
    assert report["prior"] == "prior, not a historical page size"
    assert report["status"] == "Ranked assembly hypotheses."
    lines = report["lines"]
    assert isinstance(lines, list) and lines
    assert lines[0].startswith("Rank 1 assembly hypothesis")
    assert all("assembly hypothesis" in line for line in lines)
    assert all("the page" not in line for line in lines)
    assert report["frame"] == "page_global_mm"
    assert report["placements"] >= 1
    assert "page_global_mm" in report["detail"]
    assert "Unplaced fragments" in report["detail"]
    assert "Contained join hypotheses" in report["detail"]
    assert report["heading"].startswith("Showing ")
    assert report["thread_id"] not in (0, report["ui_thread_id"])
    assert report["changed"] > 0
