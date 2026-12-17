"""Working reconstructions dock: hidden, append-only, hypothesis label.

The default docks stay where they are. Rank joins, Reject hypothesis,
Keep as hypothesis, and Defer stay on the joins dock. Synthetic fixtures
only: the recorded assembly id is a UUID, not a scanned leaf.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

_ASSEMBLY = "00000000-0000-4000-8000-000000000010"
_OFFSCREEN = r"""
import json
import os
import sys
import uuid
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QDockWidget, QPushButton

from prw.workbench_qt import WorkbenchWindow

RANK_BUTTONS = (
    "Rank joins",
    "Reject hypothesis",
    "Keep as hypothesis",
    "Defer",
)
ASSEMBLY = uuid.UUID(sys.argv[2])
root = Path(sys.argv[1])


def dock_facts(window):
    docks = {}
    for dock in window.findChildren(QDockWidget):
        docks[dock.objectName()] = {
            "area": window.dockWidgetArea(dock).name,
            "visible": dock.isVisible(),
            "title": dock.windowTitle(),
        }
    return docks


app = QApplication(["prw-working-reconstruction"])
window = WorkbenchWindow()
window.show()
app.processEvents()
buttons = [button.text() for button in window.findChildren(QPushButton)]
listed = False
for action in window.menuBar().actions():
    menu = action.menu()
    if menu is None or menu.title().replace("&", "") != "View":
        continue
    listed = any(
        item.text() == "Working reconstructions" for item in menu.actions()
    )
window.hypotheses.addItem("Rank 1 hypothesis")
dock = window.reconstructions_dock
dock.name_field.field.setText("fol-12 trial B")
dock.save_button.click()
app.processEvents()
before_project = dock.status.text()
window.open_project_at(root / "project", create=True)
app.processEvents()
dock.save_button.click()
app.processEvents()
without_assembly = dock.status.text()
dock._assembly_head = lambda: ASSEMBLY
dock.save_button.click()
app.processEvents()
saved = [dock.hypotheses.item(i).text() for i in range(dock.hypotheses.count())]
saved_status = dock.status.text()
saved_detail = dock.detail.text()
dock._assembly_status = lambda assembly_id: "contested"
dock._on_selected()
contested = dock.detail.text()
dock.name_field.field.setText("fol-12 trial C")
dock.rename_button.click()
app.processEvents()
renamed = [dock.hypotheses.item(i).text() for i in range(dock.hypotheses.count())]
rename_status = dock.status.text()
dock.reopen_button.click()
app.processEvents()
reopen_status = dock.status.text()
joins = [window.hypotheses.item(i).text() for i in range(window.hypotheses.count())]
payload = {
    "docks": dock_facts(window),
    "buttons": {name: buttons.count(name) for name in RANK_BUTTONS},
    "listed": listed,
    "before_project": before_project,
    "without_assembly": without_assembly,
    "saved": saved,
    "saved_status": saved_status,
    "saved_detail": saved_detail,
    "contested": contested,
    "renamed": renamed,
    "rename_status": rename_status,
    "reopen_status": reopen_status,
    "joins": joins,
    "reminder": window.hypothesis_label.text(),
}
print(json.dumps(payload), flush=True)
sys.stdout.flush()
os._exit(0)
"""


def test_dock_records_a_hypothesis_and_stays_hidden(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", _OFFSCREEN, str(tmp_path), _ASSEMBLY],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert completed.returncode == 0, completed.stderr
    loaded = json.loads(completed.stdout)
    assert isinstance(loaded, dict)
    docks = loaded["docks"]
    assert docks["fragmentsDock"]["area"] == "LeftDockWidgetArea"
    assert docks["fragmentsDock"]["visible"] is True
    assert docks["joinsDock"]["visible"] is True
    assert docks["inspectorDock"]["visible"] is True
    assert docks["assembliesDock"]["visible"] is False
    assert docks["reconstructionsDock"]["visible"] is False
    assert docks["reconstructionsDock"]["area"] == "RightDockWidgetArea"
    assert docks["reconstructionsDock"]["title"] == "Working reconstructions"
    assert loaded["buttons"] == {
        name: 1
        for name in (
            "Rank joins",
            "Reject hypothesis",
            "Keep as hypothesis",
            "Defer",
        )
    }
    assert loaded["listed"] is True
    assert loaded["reminder"] == "Every join is a hypothesis. Rank 1 is not a mate."
    assert "Open a project" in loaded["before_project"]
    assert "Select an assembly hypothesis" in loaded["without_assembly"]
    label = "Working reconstruction (hypothesis): fol-12 trial B"
    renamed = "Working reconstruction (hypothesis): fol-12 trial C"
    assert loaded["saved"] == [label]
    assert loaded["saved_status"] == label
    assert label in loaded["saved_detail"]
    assert _ASSEMBLY in loaded["saved_detail"]
    assert "hypothesis" in loaded["saved_detail"]
    assert "contested" in loaded["contested"]
    assert loaded["renamed"] == [label, renamed]
    assert loaded["rename_status"] == renamed
    assert renamed in loaded["reopen_status"]
    assert "not in the current assembly list" in loaded["reopen_status"]
    assert loaded["joins"] == ["Rank 1 hypothesis"]
    blob = json.dumps(loaded)
    assert "the reconstruction" not in blob
    assert "correct join" not in blob
    print(completed.stdout)
