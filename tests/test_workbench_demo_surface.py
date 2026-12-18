"""The launch flags and decision strings the workbench demo shows are frozen.

``prw-workbench`` is shown to readers as it is. A later change may add a
flag, a button, or a string. It may not rename or reword one that exists
without this file changing in the same commit, and the failure names the
flag or label that moved.

* ``FLAGS`` pins every ``prw-workbench`` launch flag: its option string,
  action, arity, type, default, and choices. A flag that is missing or
  changed fails. A flag that is not pinned also fails, so adding one is a
  deliberate edit here: append its entry. Never edit an existing entry to
  make a drifted flag pass.
* ``BUTTONS`` and ``TEXT`` pin the button labels and the banner, note, and
  status strings of the workbench and review windows. They are written out
  here on purpose. Importing them from ``src/prw`` would pass after any
  rewording.

The parent process does not import Qt. Each check runs in a child process,
the way ``tests/test_workbench_window.py`` does.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Each pin is the argparse view of one flag, not the help wording.
FLAGS: dict[str, dict[str, object]] = {
    "--image": {
        "dest": "images",
        "action": "_AppendAction",
        "nargs": 2,
        "metavar": ["LABEL", "PATH"],
        "type": None,
        "default": [],
        "choices": None,
    },
    "--foreground-threshold": {
        "dest": "foreground_threshold",
        "action": "_StoreAction",
        "nargs": None,
        "metavar": None,
        "type": "int",
        "default": 1,
        "choices": None,
    },
    "--border-mount-treatment": {
        "dest": "border_mount_treatment",
        "action": "_StoreAction",
        "nargs": None,
        "metavar": None,
        "type": None,
        "default": None,
        "choices": ["not_above_frame_split", "frame_mode_support"],
    },
    "--pixels-per-mm": {
        "dest": "pixels_per_mm",
        "action": "_StoreAction",
        "nargs": None,
        "metavar": None,
        "type": "float",
        "default": None,
        "choices": None,
    },
    "--uncertainty": {
        "dest": "uncertainty",
        "action": "_StoreAction",
        "nargs": None,
        "metavar": None,
        "type": "float",
        "default": None,
        "choices": None,
    },
    "--minimum-edge-length-mm": {
        "dest": "minimum_edge_length_mm",
        "action": "_StoreAction",
        "nargs": None,
        "metavar": None,
        "type": "float",
        "default": 0.0,
        "choices": None,
    },
    "--code-version": {
        "dest": "code_version",
        "action": "_StoreAction",
        "nargs": None,
        "metavar": None,
        "type": None,
        "default": "0.0.0",
        "choices": None,
    },
    "--n": {
        "dest": "n",
        "action": "_StoreAction",
        "nargs": None,
        "metavar": None,
        "type": "int",
        "default": 10,
        "choices": None,
    },
    "--theme": {
        "dest": "theme",
        "action": "_StoreAction",
        "nargs": None,
        "metavar": None,
        "type": None,
        "default": "light",
        "choices": ["light", "dark"],
    },
    "--executor": {
        "dest": "executor",
        "action": "_StoreAction",
        "nargs": None,
        "metavar": None,
        "type": None,
        "default": "thread",
        "choices": ["thread", "process"],
    },
}

BUTTONS = (
    "Accept assembly hypothesis",
    "Accept reading",
    "Add image",
    "Cancel recognition",
    "Defer",
    "Defer assembly hypothesis",
    "Defer reading",
    "Download model",
    "Finish line",
    "Home view",
    "Keep as hypothesis",
    "Load synthetic pair",
    "Rank joins",
    "Recognize lines",
    "Record human reading",
    "Reject assembly hypothesis",
    "Reject contained join hypothesis",
    "Reject hypothesis",
    "Reject reading",
    "Remove image",
    "Rename",
    "Reopen",
    "Save working reconstruction",
    "Search assemblies",
)

REVIEW_BUTTONS = (
    "Add image",
    "Defer",
    "Keep as hypothesis",
    "Load synthetic pair",
    "Rank joins",
    "Reject hypothesis",
    "Remove image",
)

BANNER = (
    "These joins are hypotheses. Each row is a hypothesis. Rank 1 is the "
    "first row of the physical score sort. It is not a historical join and "
    "it is not the answer."
)
NOTE = (
    "A validation decision does not delete other hypotheses and does not "
    "change epistemic class."
)
REMINDER = "Every join is a hypothesis. Rank 1 is not a mate."

TEXT = {
    "workbench window title": "Parchment Reconstruction Workbench — hypotheses",
    "workbench banner": BANNER,
    "workbench decision note": NOTE,
    "workbench hypothesis reminder": REMINDER,
    "workbench status on open": "Add images, then rank joins.",
    "workbench status on rank without images": (
        "A pool image is one label and one existing path."
    ),
    "workbench list heading on open": "Ranked join hypotheses",
    "workbench legend on open": "Select a hypothesis to pose it on the canvas.",
    "workbench frame label on open": "frame — · unit —",
    "workbench status after rank": "Ranked hypotheses.",
    "workbench list heading after rank": "Showing 10 of 32 hypotheses.",
    "workbench status after a decision": (
        "Recorded a validation decision. The other hypotheses stay."
    ),
    "review banner": BANNER,
    "review decision note": NOTE,
    "review list heading on open": "Ranked join hypotheses",
}

DECISION_LINES = {
    "Reject hypothesis": ("rejected-via-ValidationDecision", "validation reject"),
    "Keep as hypothesis": ("status proposed", "validation accept"),
    "Defer": ("status proposed", "validation defer"),
}

_FLAG_DRIVER = """
import json

from prw.workbench_qt import _parser

parser = _parser()
out = {"prog": parser.prog}
for action in parser._actions:
    if not action.option_strings or "--help" in action.option_strings:
        continue
    if len(action.option_strings) != 1:
        raise SystemExit(f"flag aliases changed: {action.option_strings}")
    out[action.option_strings[0]] = {
        "dest": action.dest,
        "action": type(action).__name__,
        "nargs": action.nargs,
        "metavar": list(action.metavar)
        if isinstance(action.metavar, tuple)
        else action.metavar,
        "type": None if action.type is None else action.type.__name__,
        "default": action.default,
        "choices": None if action.choices is None else list(action.choices),
    }
print(json.dumps(out), flush=True)
"""

_TEXT_DRIVER = """
import json
import os
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from prw.review_qt import ReviewWindow
from prw.synthetic_tear import generate_synthetic_leaf
from prw.workbench_qt import WorkbenchWindow


def buttons(window):
    return sorted(b.text() for b in window.findChildren(QPushButton))


def click(window, text):
    matches = [b for b in window.findChildren(QPushButton) if b.text() == text]
    if len(matches) != 1:
        return False
    matches[0].click()
    return True


def lines(window):
    return [
        window.hypotheses.item(i).text() for i in range(window.hypotheses.count())
    ]


app = QApplication(["prw-workbench-surface-test"])
out = {}
review = ReviewWindow()
out["review buttons"] = buttons(review)
out["review banner"] = review.banner.text()
out["review decision note"] = review.decision_note.text()
out["review list heading on open"] = review.list_heading.text()

window = WorkbenchWindow()
out["workbench buttons"] = buttons(window)
out["workbench window title"] = window.windowTitle()
out["workbench banner"] = window.banner.text()
out["workbench decision note"] = window.decision_note.text()
out["workbench hypothesis reminder"] = window.hypothesis_label.text()
out["workbench status on open"] = window.status_label.text()
out["workbench list heading on open"] = window.list_heading.text()
out["workbench legend on open"] = window.legend.text()
out["workbench frame label on open"] = window.frame_label.text()
out["rank button text"] = window.rank_button.text()
out["rank click found"] = click(window, "Rank joins")
out["workbench status on rank without images"] = window.status_label.text()

with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    generate_synthetic_leaf(
        root / "benchmarks",
        images_dir=root / "images",
        missing_fragment_percentage=0,
        edge_erosion=0,
        rotation=0,
        lighting_variation=0,
        random_seed=3,
        code_version="surface-test",
    )
    found = sorted((root / "images").glob("fragment-*.tif"))
    window.add_pool_image("piece-a", found[0])
    window.add_pool_image("piece-b", found[2])
    window.set_parameters(
        foreground_threshold=1,
        pixels_per_mm=10,
        uncertainty=0.1,
        minimum_edge_length_mm=0,
        code_version="surface-test",
    )
    window.show()
    loop = QEventLoop()
    window.settled.connect(loop.quit)
    QTimer.singleShot(60000, loop.quit)
    window.rank()
    loop.exec()
    out["workbench status after rank"] = window.status_label.text()
    out["workbench list heading after rank"] = window.list_heading.text()
    out["rows after rank"] = len(lines(window))
    out["first row after rank"] = lines(window)[0] if lines(window) else None
    decided = {}
    for row, label in enumerate(("Reject hypothesis", "Keep as hypothesis", "Defer")):
        window.hypotheses.setCurrentRow(row)
        found_button = click(window, label)
        decided[label] = {
            "button found": found_button,
            "line": lines(window)[row],
            "status": window.status_label.text(),
        }
    out["decisions"] = decided
    out["workbench status after a decision"] = window.status_label.text()

print(json.dumps(out), flush=True)
sys.stdout.flush()
os._exit(0)
"""


def _child(source: str, *args: str, offscreen: bool = False) -> str:
    env = os.environ.copy()
    if offscreen:
        env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-c", source, *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=ROOT,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


def _help_flags() -> list[str]:
    """Option strings in ``prw-workbench --help``, in printed order."""
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, "-m", "prw.workbench_window", "--help"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=ROOT,
    )
    assert completed.returncode == 0, completed.stderr
    flags: list[str] = []
    in_options = False
    for line in completed.stdout.splitlines():
        if line.startswith("options:"):
            in_options = True
            continue
        match = re.match(r"^  (-{1,2}[A-Za-z][\w-]*)", line)
        if in_options and match:
            flags.append(match.group(1))
    return flags


def test_workbench_help_lists_exactly_the_pinned_launch_flags() -> None:
    printed = set(_help_flags()) - {"-h", "--help"}
    pinned = set(FLAGS)
    drift = [
        f"prw-workbench --help no longer lists {flag}. Restore it, do not drop it "
        "from FLAGS."
        for flag in sorted(pinned - printed)
    ] + [
        f"prw-workbench --help lists {flag} and FLAGS does not pin it. A new flag "
        "is allowed: append its entry to FLAGS."
        for flag in sorted(printed - pinned)
    ]
    assert not drift, "\n".join(drift)


def test_workbench_parser_pins_each_launch_flag() -> None:
    parsed = json.loads(_child(_FLAG_DRIVER))
    assert parsed.pop("prog") == "prw-workbench", "the parser prog name changed"
    drift: list[str] = []
    for flag, expected in FLAGS.items():
        actual = parsed.get(flag)
        if actual is None:
            drift.append(f"{flag}: missing from the prw-workbench parser.")
            continue
        for key, want in expected.items():
            if actual[key] != want:
                drift.append(
                    f"{flag}: {key} changed. Expected {want!r}, found {actual[key]!r}."
                )
    for flag in sorted(set(parsed) - set(FLAGS)):
        drift.append(f"{flag}: not pinned in FLAGS. Append its entry.")
    assert not drift, "\n".join(drift)


def test_code_version_flag_defaults_to_the_package_version() -> None:
    from prw import __version__

    assert FLAGS["--code-version"]["default"] == __version__, (
        "the --code-version pin and prw.__version__ disagree"
    )


def test_prw_workbench_console_script_points_at_the_same_entry() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = project["project"]["scripts"]
    assert scripts.get("prw-workbench") == "prw.workbench_window:main", (
        f"console script prw-workbench is {scripts.get('prw-workbench')!r}"
    )
    assert scripts.get("prw-review") == "prw.review_window:main", (
        f"console script prw-review is {scripts.get('prw-review')!r}"
    )


@pytest.fixture(scope="module")
def surface() -> dict[str, object]:
    report: dict[str, object] = json.loads(_child(_TEXT_DRIVER, offscreen=True))
    return report


def _label_drift(window: str, expected: tuple[str, ...], actual: object) -> list[str]:
    assert isinstance(actual, list)
    drift = [
        f"{window} button label {label!r} is gone. Buttons present: {actual}."
        for label in expected
        if label not in actual
    ]
    drift += [
        f"{window} has a button {label!r} that the golden does not list. A "
        "renamed button lands here too. A new button is allowed: append it."
        for label in actual
        if label not in expected
    ]
    return drift


def test_workbench_button_labels_are_frozen(surface: dict[str, object]) -> None:
    drift = _label_drift("workbench", BUTTONS, surface["workbench buttons"])
    if surface["rank button text"] != "Rank joins":
        drift.append(
            f"the workbench rank_button reads {surface['rank button text']!r}, "
            "expected 'Rank joins'."
        )
    assert not drift, "\n".join(drift)


def test_review_button_labels_are_frozen(surface: dict[str, object]) -> None:
    drift = _label_drift("review", REVIEW_BUTTONS, surface["review buttons"])
    assert not drift, "\n".join(drift)


def test_banner_note_and_status_strings_are_frozen(
    surface: dict[str, object],
) -> None:
    drift = (
        []
        if surface["rank click found"]
        else [
            "the Rank joins button was not found to click, so the status after "
            "ranking without images was not read."
        ]
    )
    drift += [
        f"{name}: expected {want!r}, found {surface.get(name)!r}."
        for name, want in TEXT.items()
        if surface.get(name) != want
    ]
    assert not drift, "\n".join(drift)


def test_decision_buttons_append_a_visible_decision(
    surface: dict[str, object],
) -> None:
    assert surface["rows after rank"] == 10
    first = surface["first row after rank"]
    assert isinstance(first, str)
    assert first.startswith("Rank 1 hypothesis"), first
    decisions = surface["decisions"]
    assert isinstance(decisions, dict)
    drift: list[str] = []
    for label, needles in DECISION_LINES.items():
        record = decisions.get(label)
        if record is None or record["button found"] is not True:
            drift.append(f"button {label!r} was not found to click.")
            continue
        for needle in needles:
            if needle not in record["line"]:
                drift.append(
                    f"{label!r} no longer writes {needle!r} on its row: "
                    f"{record['line']!r}."
                )
        if "hypothesis" not in record["line"]:
            drift.append(f"{label!r} row no longer says hypothesis.")
        if record["status"] != TEXT["workbench status after a decision"]:
            drift.append(f"{label!r} status is {record['status']!r}.")
    assert not drift, "\n".join(drift)
