"""Readings dock: hidden, one fragment, class and text status on every row.

The default docks stay where they are. Rank joins, Reject hypothesis,
Keep as hypothesis, and Defer stay on the joins dock. A reading stays an
interpretation. Accept appends a validation decision and does not rewrite
the row. Synthetic fixtures only.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unicodedata
import uuid
from pathlib import Path

from prw.reading_log import (
    commit_human_reading,
    grapheme_inputs,
    load_reading_rows,
    parse_ink_region,
    store_reading,
)
from prw.readings import GraphemeHypothesis, ReadingHypothesis
from prw.readings_view import READING_NOTE, UNRANKED, readings_heading
from prw.review import LOCAL_OPERATOR
from prw.store import ProjectStore, init_project
from prw.validation import commit_validation, load_validation_log

_WHEN = "2026-12-17T12:00:00Z"
_LATER = "2026-12-17T12:00:01Z"
_ANCHOR = uuid.UUID("00000000-0000-4000-8000-000000000010")
_OTHER = uuid.UUID("00000000-0000-4000-8000-000000000099")
_FRAME = uuid.UUID("00000000-0000-4000-8000-000000000011")
_REGION = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0))
_INK = "0,0;1,0;1,1"
_SESSION = "session-1"

_OFFSCREEN = r"""
import json
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QDockWidget, QPushButton

from prw.readings_view import readings_heading
from prw.workbench_qt import WorkbenchWindow

RANK_BUTTONS = (
    "Rank joins",
    "Reject hypothesis",
    "Keep as hypothesis",
    "Defer",
)
root = Path(sys.argv[1])
anchor = sys.argv[2]
frame = sys.argv[3]


def lines(dock):
    return [dock.hypotheses.item(i).text() for i in range(dock.hypotheses.count())]


def snapshot(store):
    readings = []
    graphemes = []
    for item in store.connection.execute(
        'SELECT "id" FROM "reading_hypothesis" ORDER BY rowid'
    ):
        readings.append(store.fetch("reading_hypothesis", str(item["id"])))
    for item in store.connection.execute(
        'SELECT "id" FROM "grapheme_hypothesis" ORDER BY rowid'
    ):
        graphemes.append(store.fetch("grapheme_hypothesis", str(item["id"])))
    return readings, graphemes


app = QApplication(["prw-readings-dock"])
window = WorkbenchWindow()
window.show()
app.processEvents()
buttons = [button.text() for button in window.findChildren(QPushButton)]
listed = False
for action in window.menuBar().actions():
    menu = action.menu()
    if menu is None or menu.title().replace("&", "") != "View":
        continue
    listed = any(item.text() == "Readings" for item in menu.actions())
docks = {}
for dock_widget in window.findChildren(QDockWidget):
    docks[dock_widget.objectName()] = {
        "area": window.dockWidgetArea(dock_widget).name,
        "visible": dock_widget.isVisible(),
        "title": dock_widget.windowTitle(),
    }
window.hypotheses.addItem("Rank 1 hypothesis")
dock = window.readings_dock
dock.record_button.click()
app.processEvents()
before_project = dock.status.text()
window.open_project_at(root / "project", create=False)
app.processEvents()
dock.fragment_field.field.setText(anchor)
dock.load_fragment()
app.processEvents()
machine_lines = lines(dock)
heading = dock.list_heading.text()
dock.hypotheses.setCurrentRow(0)
app.processEvents()
dock.corrects.setChecked(True)
dock.frame_field.field.setText(frame)
dock.ink_field.field.setText("0,0;1,0;1,1")
dock.text_field.field.setText("\u03b2")
dock.record_button.click()
app.processEvents()
corrected = lines(dock)
correction_detail = dock.detail.text()
dock.corrects.setChecked(False)
dock.unclear.setChecked(True)
dock.text_field.field.setText("\u03b3")
dock.record_button.click()
app.processEvents()
with_unclear = lines(dock)
store = window._project
before = snapshot(store)
dock.hypotheses.setCurrentRow(1)
app.processEvents()
dock.accept_button.click()
app.processEvents()
accepted = lines(dock)
accept_status = dock.status.text()
dock.hypotheses.setCurrentRow(0)
app.processEvents()
dock.defer_button.click()
app.processEvents()
deferred = lines(dock)
dock.hypotheses.setCurrentRow(1)
app.processEvents()
dock.reject_button.click()
app.processEvents()
rejected = lines(dock)
after = snapshot(store)
decisions = store.connection.execute(
    'SELECT COUNT(*) FROM "validation_decision"'
).fetchone()
joins = [window.hypotheses.item(i).text() for i in range(window.hypotheses.count())]
payload = {
    "docks": docks,
    "buttons": {name: buttons.count(name) for name in RANK_BUTTONS},
    "listed": listed,
    "before_project": before_project,
    "heading": heading,
    "machine_lines": machine_lines,
    "corrected": corrected,
    "correction_detail": correction_detail,
    "with_unclear": with_unclear,
    "accepted": accepted,
    "accept_status": accept_status,
    "deferred": deferred,
    "rejected": rejected,
    "unchanged": before == after,
    "decisions": int(decisions[0]),
    "joins": joins,
    "reminder": window.hypothesis_label.text(),
    "note": dock.reminder.text(),
}
print(json.dumps(payload), flush=True)
sys.stdout.flush()
os._exit(0)
"""


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    (home / "AppData" / "Local").mkdir(parents=True)
    return home


def _open(tmp_path: Path) -> tuple[Path, ProjectStore]:
    home = _home(tmp_path)
    project = tmp_path / "project"
    store = init_project(project, home=home, env={}, platform="linux")
    return project, store


def _machine(text: str = "\u03b1") -> tuple[ReadingHypothesis, GraphemeHypothesis]:
    run_id = uuid.uuid4()
    provenance_id = uuid.uuid4()
    draft = ReadingHypothesis.create(
        run_id=run_id,
        anchor_id=_ANCHOR,
        texts=(text,),
        grapheme_ids=(uuid.uuid4(),),
        script="Grek",
        language="grc",
        provenance_id=provenance_id,
    )
    grapheme = GraphemeHypothesis.create(
        reading_id=draft.id,
        text=text,
        frame_id=_FRAME,
        ink_region=_REGION,
        run_id=run_id,
        position=0,
    )
    reading = ReadingHypothesis.create(
        run_id=run_id,
        anchor_id=_ANCHOR,
        texts=(text,),
        grapheme_ids=(grapheme.id,),
        script="Grek",
        language="grc",
        provenance_id=provenance_id,
    )
    return reading, grapheme


def test_rows_keep_class_producer_status_and_a_decision_does_not_retype(
    tmp_path: Path,
) -> None:
    _project, store = _open(tmp_path)
    machine, grapheme = _machine()
    store_reading(store, machine, (grapheme,), recorded_at=_WHEN, actor=LOCAL_OPERATOR)
    other_draft = ReadingHypothesis.create(
        run_id=uuid.uuid4(),
        anchor_id=_OTHER,
        texts=("\u03b4",),
        grapheme_ids=(uuid.uuid4(),),
        script="Grek",
        language="grc",
        provenance_id=uuid.uuid4(),
    )
    other_letter = GraphemeHypothesis.create(
        reading_id=other_draft.id,
        text="\u03b4",
        frame_id=_FRAME,
        ink_region=_REGION,
        run_id=other_draft.run_id,
        position=0,
    )
    assert other_draft.run_id is not None
    other_stored = ReadingHypothesis.create(
        run_id=other_draft.run_id,
        anchor_id=_OTHER,
        texts=("\u03b4",),
        grapheme_ids=(other_letter.id,),
        script="Grek",
        language="grc",
        provenance_id=other_draft.provenance_id,
    )
    store_reading(
        store,
        other_stored,
        (other_letter,),
        recorded_at=_WHEN,
        actor=LOCAL_OPERATOR,
    )
    nfd = unicodedata.normalize("NFD", "\u03ac")
    human = commit_human_reading(
        store,
        anchor_id=_ANCHOR,
        script="Grek",
        language="grc",
        session_id=_SESSION,
        frame_id=_FRAME,
        graphemes=grapheme_inputs(nfd, "unclear", parse_ink_region(_INK)),
        supersedes_id=machine.id,
        text_line_id=None,
        recorded_at=_LATER,
        actor=LOCAL_OPERATOR,
    )
    before = store.fetch("reading_hypothesis", str(machine.id))
    before_letter = store.fetch("grapheme_hypothesis", str(grapheme.id))
    before_human = store.fetch("reading_hypothesis", str(human.id))
    rows = load_reading_rows(store, _ANCHOR)
    assert [row.anchor_id for row in rows] == [_ANCHOR, _ANCHOR]
    assert all(row.epistemic_class == "interpretation" for row in rows)
    machine_line = rows[0].line()
    human_line = rows[1].line()
    assert "class interpretation" in machine_line
    assert "producer machine" in machine_line
    assert "text status ocr_inferred" in machine_line
    assert "validation" not in machine_line
    assert "class interpretation" in human_line
    assert "producer human" in human_line
    assert "text status unclear" in human_line
    assert rows[1].text == "\u03ac"
    assert rows[1].supersedes_id == machine.id
    assert load_reading_rows(store, _OTHER)[0].producer == "machine"
    assert "\u03b4" in load_reading_rows(store, _OTHER)[0].line()
    result = load_validation_log(store).decide(
        human.id,
        "accept",
        actor=LOCAL_OPERATOR,
        decided_at=_LATER,
        comment="keep the human reading",
    )
    assert result.epistemic_class == "interpretation"
    assert result.status_events == ()
    commit_validation(store, result)
    accepted = load_reading_rows(store, _ANCHOR)
    assert "validation accept" in accepted[1].line()
    assert "text status unclear" in accepted[1].line()
    assert accepted[1].line().index("text status") < accepted[1].line().index(
        "validation"
    )
    assert "producer machine" in accepted[0].line()
    assert "validation" not in accepted[0].line()
    assert store.fetch("reading_hypothesis", str(machine.id)) == before
    assert store.fetch("grapheme_hypothesis", str(grapheme.id)) == before_letter
    assert store.fetch("reading_hypothesis", str(human.id)) == before_human
    human_letters = store.connection.execute(
        'SELECT "text_status" FROM "grapheme_hypothesis" WHERE "reading_id" = ?',
        (str(human.id),),
    ).fetchall()
    assert [item["text_status"] for item in human_letters] == ["unclear"]
    try:
        store_reading(
            store, machine, (grapheme,), recorded_at=_WHEN, actor=LOCAL_OPERATOR
        )
    except ValueError as exc:
        assert "inserted once" in str(exc)
    else:
        raise AssertionError("a repeated reading was stored")
    try:
        commit_human_reading(
            store,
            anchor_id=_ANCHOR,
            script="Grek",
            language="grc",
            session_id=_SESSION,
            frame_id=_FRAME,
            graphemes=grapheme_inputs("\u03b1", "missing", _REGION),
            supersedes_id=None,
            text_line_id=None,
            recorded_at=_WHEN,
            actor=LOCAL_OPERATOR,
        )
    except ValueError as exc:
        assert "missing is not a grapheme status" in str(exc)
    else:
        raise AssertionError("missing was stored as a grapheme status")
    try:
        commit_human_reading(
            store,
            anchor_id=_ANCHOR,
            script="Grek",
            language="grc",
            session_id="session-2",
            frame_id=_FRAME,
            graphemes=grapheme_inputs("\u03b1", "human_read", _REGION),
            supersedes_id=None,
            text_line_id=None,
            recorded_at=_WHEN,
            actor="named-scholar",
        )
    except ValueError as exc:
        assert "local-operator" in str(exc)
    else:
        raise AssertionError("a named actor was stored")
    store.close()


def test_dock_lists_class_producer_and_text_status_and_stays_hidden(
    tmp_path: Path,
) -> None:
    project, store = _open(tmp_path)
    machine, grapheme = _machine()
    store_reading(store, machine, (grapheme,), recorded_at=_WHEN, actor=LOCAL_OPERATOR)
    store.close()
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", _OFFSCREEN, str(tmp_path), str(_ANCHOR), str(_FRAME)],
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
    assert docks["readingsDock"]["visible"] is False
    assert docks["readingsDock"]["area"] == "RightDockWidgetArea"
    assert docks["readingsDock"]["title"] == "Readings"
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
    assert loaded["heading"] == readings_heading()
    assert loaded["note"] == readings_heading()
    assert READING_NOTE in loaded["heading"]
    assert UNRANKED in loaded["heading"]
    assert loaded["machine_lines"] == [loaded["machine_lines"][0]]
    machine_line = loaded["machine_lines"][0]
    assert "class interpretation" in machine_line
    assert "producer machine" in machine_line
    assert "text status ocr_inferred" in machine_line
    assert "line none" in machine_line
    assert len(loaded["corrected"]) == 2
    assert loaded["corrected"][0] == machine_line
    human_line = loaded["corrected"][1]
    assert "class interpretation" in human_line
    assert "producer human" in human_line
    assert "text status human_read" in human_line
    assert str(machine.id) in loaded["correction_detail"]
    assert "The earlier reading stays." in loaded["correction_detail"]
    assert len(loaded["with_unclear"]) == 3
    unclear_line = loaded["with_unclear"][2]
    assert "class interpretation" in unclear_line
    assert "producer human" in unclear_line
    assert "text status unclear" in unclear_line
    assert loaded["accepted"][0] == machine_line
    assert "validation" not in loaded["accepted"][0]
    assert "validation accept" in loaded["accepted"][1]
    assert "text status human_read" in loaded["accepted"][1]
    assert "class interpretation" in loaded["accepted"][1]
    assert loaded["accepted"][1].index("text status") < loaded["accepted"][1].index(
        "validation"
    )
    assert "interpretation" in loaded["accept_status"]
    assert "validation accept" in loaded["deferred"][1]
    assert "validation defer" in loaded["deferred"][0]
    assert "text status ocr_inferred" in loaded["deferred"][0]
    assert "producer machine" in loaded["deferred"][0]
    assert "validation reject" in loaded["rejected"][1]
    assert "text status human_read" in loaded["rejected"][1]
    assert "validation" not in loaded["rejected"][2]
    assert "text status unclear" in loaded["rejected"][2]
    assert "producer human" in loaded["rejected"][2]
    assert loaded["unchanged"] is True
    assert loaded["decisions"] == 3
    assert loaded["joins"] == ["Rank 1 hypothesis"]
    assert project.is_dir()
    blob = json.dumps(loaded)
    assert "the reconstruction" not in blob
    assert "correct join" not in blob
    assert "original text" not in blob
