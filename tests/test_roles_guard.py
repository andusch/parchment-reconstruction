"""No stored role field, and the workbench names the local operator.

Q-PRD-01 stays closed. Scholar, imaging operator, and benchmark operator are
jobs, not stored roles. The scan reads store column names, codec dataclass
field names, and Qt object names. A name ``role`` fails the test. Stylesheet
type roles and image-manifest roles are not stored fields and are outside
this scan.

The offscreen check opens the workbench. The parent process does not import
Qt. The child prints the transcript this file asserts.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import os
import re
import subprocess
import sys
import typing
import uuid
from collections.abc import Callable
from pathlib import Path

from prw.codec import RECORD_TYPES
from prw.schema import TABLES, statements

ROOT = Path(__file__).resolve().parents[1]
_COLUMN = re.compile(
    r'^\s*"([A-Za-z_][A-Za-z0-9_]*)"\s+(?:TEXT|INTEGER|REAL|BLOB)\b',
    re.MULTILINE,
)
RANK_BUTTONS = (
    "Rank joins",
    "Reject hypothesis",
    "Keep as hypothesis",
    "Defer",
)
DOCKS = {
    "fragmentsDock": "LeftDockWidgetArea",
    "joinsDock": "RightDockWidgetArea",
    "inspectorDock": "RightDockWidgetArea",
}
REMINDER = "Every join is a hypothesis. Rank 1 is not a mate."
STATUS_ON_OPEN = "Add images, then rank joins."

_OFFSCREEN = r"""
import json
import os
import sys

from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QPushButton

from prw.workbench_qt import WorkbenchWindow

RANK_BUTTONS = (
    "Rank joins",
    "Reject hypothesis",
    "Keep as hypothesis",
    "Defer",
)
DOCKS = (
    "fragmentsDock",
    "joinsDock",
    "inspectorDock",
)


def describe(window, index):
    buttons = [button.text() for button in window.findChildren(QPushButton)]
    docks = {}
    for dock in window.findChildren(QDockWidget):
        area = window.dockWidgetArea(dock)
        docks[dock.objectName()] = {
            "area": area.name,
            "visible": dock.isVisible(),
        }
    labels = [
        label
        for label in window.statusBar().findChildren(QLabel)
        if label.objectName() == "operatorSession"
    ]
    return {
        "index": index,
        "operator_label": window.operator_label.text(),
        "session_id": window.session_id,
        "object_name": window.operator_label.objectName(),
        "operator_label_count": len(labels),
        "on_status_bar": window.operator_label in labels,
        "status": window.status_label.text(),
        "reminder": window.hypothesis_label.text(),
        "buttons": {name: buttons.count(name) for name in RANK_BUTTONS},
        "dock_names": sorted(docks),
        "docks": docks,
        "project_notice_visible": window.project_label.isVisible(),
    }


app = QApplication(["prw-workbench-roles"])
first = WorkbenchWindow()
second = WorkbenchWindow()
first.show()
second.show()
app.processEvents()
payload = {"windows": [describe(first, 1), describe(second, 2)]}
lines = ["offscreen roles guard"]
for item in payload["windows"]:
    lines.append(f"window: {item['index']}")
    lines.append(f"operator label: {item['operator_label']}")
    lines.append(f"session id: {item['session_id']}")
    lines.append(f"object name: {item['object_name']}")
    lines.append(f"operator labels: {item['operator_label_count']}")
    lines.append(f"status on open: {item['status']}")
    lines.append(f"hypothesis reminder: {item['reminder']}")
    for name in RANK_BUTTONS:
        lines.append(f"button {name}: {item['buttons'][name]}")
    for name in DOCKS:
        dock = item["docks"][name]
        shown = "visible" if dock["visible"] else "hidden"
        lines.append(f"dock {name}: {dock['area']} {shown}")
    notice = "visible" if item["project_notice_visible"] else "hidden"
    lines.append(f"project notice: {notice}")
left = payload["windows"][0]["session_id"]
right = payload["windows"][1]["session_id"]
differ = "yes" if left != right else "no"
lines.append("sessions differ: " + differ)
text = "\n".join(lines)
print(text, flush=True)
print(json.dumps(payload), flush=True)
sys.stdout.flush()
os._exit(0)
"""


def _refuse_role(kind: str, names: tuple[str, ...]) -> None:
    assert names, f"the {kind} scan found no names"
    hits = sorted(name for name in names if name == "role")
    assert not hits, f"a {kind} name 'role' exists"


def schema_column_names() -> tuple[str, ...]:
    """Column names in the logical schema version 3 CREATE TABLE statements."""
    declared: list[str] = ["version", "name"]
    for table in TABLES:
        declared.append("id")
        declared.extend(column.name for column in table.columns)
    created: list[str] = []
    tables = 0
    for statement in statements():
        if not statement.startswith("CREATE TABLE"):
            continue
        tables += 1
        found = _COLUMN.findall(statement)
        assert found, statement
        created.extend(found)
    assert tables == len(TABLES) + 1
    assert sorted(created) == sorted(declared)
    return tuple(created)


def _walk_hint(hint: object, walk: Callable[[object], None]) -> None:
    origin = typing.get_origin(hint)
    if origin is None:
        walk(hint)
        return
    for arg in typing.get_args(hint):
        _walk_hint(arg, walk)


def codec_field_names() -> tuple[str, ...]:
    """Dataclass field names the codec encodes, including nested records."""
    seen: set[type] = set()
    names: list[str] = []

    def walk(record_type: object) -> None:
        if not isinstance(record_type, type) or not dataclasses.is_dataclass(
            record_type
        ):
            return
        if record_type in seen:
            return
        seen.add(record_type)
        hints = typing.get_type_hints(record_type)
        for field in dataclasses.fields(record_type):
            names.append(field.name)
            _walk_hint(hints.get(field.name, field.type), walk)

    for record_type in RECORD_TYPES:
        walk(record_type)
    assert seen, "the codec scan found no record types"
    return tuple(names)


def ui_object_names() -> tuple[str, ...]:
    """String literals passed to ``setObjectName`` under ``src/prw``."""
    root = ROOT / "src" / "prw"
    found: list[str] = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr != "setObjectName":
                continue
            if len(node.args) != 1 or not isinstance(node.args[0], ast.Constant):
                raise AssertionError(
                    f"{path}:{node.lineno} sets an object name that is not one "
                    "string literal."
                )
            value = node.args[0].value
            if not isinstance(value, str) or value == "":
                raise AssertionError(
                    f"{path}:{node.lineno} sets an empty or non-text object name."
                )
            found.append(value)
    return tuple(found)


def test_store_schema_codec_and_ui_have_no_role_field() -> None:
    columns = schema_column_names()
    fields = codec_field_names()
    objects = ui_object_names()
    assert "operator_id" in columns
    assert "session_id" in columns
    assert "operator_id" in fields
    assert "session_id" in fields
    assert "operatorSession" in objects
    assert "fragmentsDock" in objects
    _refuse_role("store schema column", columns)
    _refuse_role("codec field", fields)
    _refuse_role("UI object", objects)


def test_a_role_name_fails_the_scan() -> None:
    try:
        _refuse_role("store schema column", ("operator_id", "role"))
    except AssertionError as exc:
        assert "role" in str(exc)
    else:
        raise AssertionError("a role column was accepted")


def _offscreen() -> tuple[str, dict[str, object]]:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", _OFFSCREEN],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=ROOT,
    )
    assert completed.returncode == 0, completed.stderr
    lines = completed.stdout.splitlines()
    assert lines, completed.stderr
    payload_line = lines[-1]
    transcript = "\n".join(lines[:-1])
    loaded = json.loads(payload_line)
    if not isinstance(loaded, dict):
        raise AssertionError("the offscreen payload is a JSON object")
    return transcript, loaded


def test_workbench_status_names_the_local_operator() -> None:
    transcript, payload = _offscreen()
    windows = payload["windows"]
    assert isinstance(windows, list)
    assert len(windows) == 2
    seen: list[str] = []
    for item in windows:
        assert isinstance(item, dict)
        session_id = item["session_id"]
        label = item["operator_label"]
        assert isinstance(session_id, str)
        assert isinstance(label, str)
        uuid.UUID(session_id)
        assert label == f"local-operator · {session_id}"
        assert "local-operator" in label
        assert item["object_name"] == "operatorSession"
        assert item["operator_label_count"] == 1
        assert item["on_status_bar"] is True
        assert item["status"] == STATUS_ON_OPEN
        assert item["reminder"] == REMINDER
        assert item["buttons"] == {name: 1 for name in RANK_BUTTONS}
        assert item["dock_names"] == sorted(
            (*DOCKS, "assembliesDock", "readingsDock", "reconstructionsDock")
        )
        docks = item["docks"]
        assert isinstance(docks, dict)
        assemblies = docks["assembliesDock"]
        assert isinstance(assemblies, dict)
        assert assemblies["area"] == "RightDockWidgetArea"
        assert assemblies["visible"] is False
        reconstructions = docks["reconstructionsDock"]
        assert isinstance(reconstructions, dict)
        assert reconstructions["area"] == "RightDockWidgetArea"
        assert reconstructions["visible"] is False
        readings = docks["readingsDock"]
        assert isinstance(readings, dict)
        assert readings["area"] == "RightDockWidgetArea"
        assert readings["visible"] is False
        for name, area in DOCKS.items():
            dock = docks[name]
            assert isinstance(dock, dict)
            assert dock["area"] == area
            assert dock["visible"] is True
        assert item["project_notice_visible"] is False
        seen.append(session_id)
        assert f"operator label: {label}" in transcript
        assert f"session id: {session_id}" in transcript
    assert seen[0] != seen[1]
    assert "sessions differ: yes" in transcript
    for name in RANK_BUTTONS:
        assert f"button {name}: 1" in transcript
    print(transcript)
