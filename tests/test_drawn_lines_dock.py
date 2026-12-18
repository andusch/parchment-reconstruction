"""Offscreen workbench: draw a line, then recognize it with a stub.

Draw lines starts unchecked. The readings dock stays hidden. Rank joins,
Reject hypothesis, Keep as hypothesis, and Defer stay on the joins dock.
The predictor is a stub. No weight file is downloaded.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from prw.drawn_lines import (
    FETCH_DECLINED,
    LINE_CAPTION,
    NO_MODEL,
    RECOGNITION_CANCELLED,
)
from prw.readings_view import READING_NOTE

_OFFSCREEN = r"""
import json
import os
import sys
import threading
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEventLoop, QPoint, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDockWidget, QMessageBox, QPushButton

from prw.drawn_lines import FETCH_DECLINED, FETCH_DONE, NO_MODEL, RECOGNITION_CANCELLED
from prw.fixture_tiff import write_fixture_tiff
from prw.review import PoolImage, RankRequest, ReviewSession
from prw.workbench import (
    load_workbench_pool,
    pixel_to_rank_translation,
    rank_point_of_pixel,
)
from prw.workbench_qt import WorkbenchWindow

RANK_BUTTONS = (
    "Rank joins",
    "Reject hypothesis",
    "Keep as hypothesis",
    "Defer",
)


def click_pixel(canvas, label, x_coord, y_coord):
    load = canvas.load()
    outline = load.pixel_outline(label)
    scale = load.pixels_per_mm
    translation = pixel_to_rank_translation(outline.polygon, scale)
    millimetres = rank_point_of_pixel(x_coord, y_coord, translation, scale)
    cell = load.cell(label)
    screen = canvas.world_to_screen(
        (cell.origin_x + millimetres[0], cell.origin_y + millimetres[1])
    )
    QTest.mouseClick(
        canvas,
        Qt.MouseButton.LeftButton,
        pos=QPoint(int(screen.x()), int(screen.y())),
    )


def wait_settled(dock):
    loop = QEventLoop()
    dock.settled.connect(loop.quit)
    QTimer.singleShot(8000, loop.quit)
    loop.exec()


root = Path(sys.argv[1])
width = 12
height = 8
samples = bytearray(width * height)
for y_coord in range(1, 7):
    for x_coord in range(1, 11):
        samples[y_coord * width + x_coord] = 255
image = root / "fragment.tif"
image.write_bytes(write_fixture_tiff(width, height, bytes(samples)))
weights = root / "medium.safetensors"
weights.write_bytes(b"weights-for-the-test")
cache = root / "cache"
cache.mkdir()

app = QApplication(["prw-drawn-lines"])
window = WorkbenchWindow()
window.resize(960, 720)
window.show()
app.processEvents()
dock = window.readings_dock
dock.set_model_cache(cache)
dock.set_model_path(weights)
dock.set_predictor(lambda _presented, _path: "\u03b1", "7.1.1")
fetches = []


def fetch(cache_dir, code_version):
    fetches.append((str(cache_dir), code_version))
    return "stub"


dock.set_fetch(fetch)
window.open_project_at(root / "project", create=True)
app.processEvents()
load = load_workbench_pool(
    RankRequest(
        images=(PoolImage(label="shelf-4", path=image),),
        foreground_threshold=1,
        pixels_per_mm=4.0,
        uncertainty=0.2,
        minimum_edge_length_mm=0,
        code_version="test-code",
        recorded_at="2026-11-09T00:00:00Z",
    )
)
assert isinstance(load.outcome, ReviewSession)
window.canvas.set_pool(load)
app.processEvents()
click_pixel(window.canvas, "shelf-4", 3.0, 3.0)
app.processEvents()
before_draw = len(window.canvas.drawn_lines())
draw_at_start = dock.draw_lines.isChecked()
dock.draw_lines.setChecked(True)
dock.half_height.field.setText("0.25")
dock._apply_half_height()
click_pixel(window.canvas, "shelf-4", 3.0, 3.0)
click_pixel(window.canvas, "shelf-4", 8.0, 3.0)
dock.finish_button.click()
app.processEvents()
finish_status = dock.status.text()
draw_on = window.canvas.draw_lines()
drawn = window.canvas.drawn_lines()
ui_thread = threading.get_ident()
dock.recognize_button.click()
wait_settled(dock)
first_status = dock.status.text()
first_stages = list(dock.stages)
first_off_thread = dock.last_thread_id not in (0, ui_thread)
reading_lines = [
    dock.hypotheses.item(index).text() for index in range(dock.hypotheses.count())
]
store = window._project
line_rows = [
    store.fetch("text_line_hypothesis", str(item["id"]))
    for item in store.connection.execute(
        'SELECT "id" FROM "text_line_hypothesis" ORDER BY rowid'
    )
]


def dismiss_no():
    box = app.activeModalWidget()
    if isinstance(box, QMessageBox):
        box.button(QMessageBox.StandardButton.No).click()


QTimer.singleShot(0, dismiss_no)
dock.download_button.click()
app.processEvents()
declined = dock.status.text()
dock.confirm_fetch(True)
for _ in range(40):
    app.processEvents()
    if fetches:
        break
gate = threading.Event()
seen = []


def slow(_presented, _path):
    seen.append(1)
    gate.wait(3)
    return "\u03b2"


dock.set_predictor(slow, "7.1.1")
click_pixel(window.canvas, "shelf-4", 3.0, 5.0)
click_pixel(window.canvas, "shelf-4", 8.0, 5.0)
dock.finish_button.click()
app.processEvents()
dock.recognize_button.click()
for _ in range(100):
    app.processEvents()
    if seen:
        break
dock.cancel_button.click()
gate.set()
wait_settled(dock)
buttons = [button.text() for button in window.findChildren(QPushButton)]
docks = {
    item.objectName(): item.isVisible()
    for item in window.findChildren(QDockWidget)
}
payload = {
    "draw_at_start": draw_at_start,
    "dock_hidden": not docks.get("readingsDock", True),
    "model_note": dock.model_note.text(),
    "caption": dock.line_caption.text(),
    "before_draw": before_draw,
    "drawn": len(drawn),
    "finish_status": finish_status,
    "draw_on": draw_on,
    "producer_fields": [
        (line.baseline_mm[0], line.region_mm[0]) for line in drawn[:1]
    ],
    "off_ui_thread": first_off_thread,
    "stages": first_stages,
    "first_status": first_status,
    "reading_lines": reading_lines,
    "stored_lines": [
        {
            "epistemic_class": row["epistemic_class"],
            "producer": row["producer"],
            "run_id": row.get("run_id"),
        }
        for row in line_rows
        if row is not None
    ],
    "status": dock.status.text(),
    "declined": declined,
    "fetches": len(fetches),
    "buttons": {name: buttons.count(name) for name in RANK_BUTTONS},
    "draw_default": dock.draw_lines.isChecked(),
    "joins": window.joins_dock.windowTitle() if hasattr(window, "joins_dock") else "",
}
print(json.dumps(payload), flush=True)
os._exit(0)
"""


def test_draw_lines_stay_off_until_checked_and_recognize_uses_a_stub(
    tmp_path: Path,
) -> None:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", _OFFSCREEN, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=40,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["before_draw"] == 0
    assert payload["draw_at_start"] is False
    assert payload["dock_hidden"] is True
    assert NO_MODEL in payload["model_note"]
    assert payload["caption"] == LINE_CAPTION
    assert payload["drawn"] == 1
    assert payload["off_ui_thread"] is True
    assert payload["stages"] == ["crop", "recognize"]
    assert len(payload["reading_lines"]) == 1
    shown = payload["reading_lines"][0]
    assert "class interpretation" in shown
    assert "producer machine" in shown
    assert "text status ocr_inferred" in shown
    assert READING_NOTE in str(payload["first_status"])
    assert payload["stored_lines"]
    assert payload["stored_lines"][0]["epistemic_class"] == "interpretation"
    assert payload["stored_lines"][0]["producer"] == "human"
    assert payload["stored_lines"][0]["run_id"] is None
    assert payload["buttons"] == {
        name: 1
        for name in (
            "Rank joins",
            "Reject hypothesis",
            "Keep as hypothesis",
            "Defer",
        )
    }
    assert payload["declined"] == FETCH_DECLINED
    assert payload["fetches"] == 1
    assert payload["status"] == RECOGNITION_CANCELLED
