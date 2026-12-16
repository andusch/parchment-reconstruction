#!/usr/bin/env python3
"""Drive ``prw-workbench`` on the offscreen Qt platform and print the window.

``prw.workbench_window.main`` blocks in ``QApplication.exec`` and prints
nothing. This script calls that entry, reads the widgets after the load
settles, drives Reject, Keep as hypothesis, and Defer, prints one JSON
object, and exits. It is part of verify-prw, not a product command.

Two driver-only flags are consumed before the real parser sees the
arguments:

* ``--load-synthetic`` presses Load synthetic pair. It takes no ``--image``.
* ``--click-rank`` takes the ``--image LABEL PATH`` pairs out of the
  arguments, adds them to the pool after the window shows, and presses
  Rank joins, so the button is the thing that starts the load.

Offscreen Qt can segfault while the process tears the platform plugin
down. The report is flushed and the process exits with ``os._exit`` so
the transcript is that report. ``tests/test_workbench_window.py`` uses
the same exit. That test is not this proof.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Sequence
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from prw.workbench_qt import WorkbenchWindow
from prw.workbench_window import main as workbench_main

_TIMEOUT_MS = 60_000
_LOADING = "Loading the pool off the UI thread."
_CONNECTED: set[int] = set()
_FINISHED = False


def main(argv: Sequence[str] | None = None) -> int:
    """Launch the workbench entry and print one JSON report."""
    args = list(sys.argv[1:] if argv is None else argv)
    load_synthetic = "--load-synthetic" in args
    click_rank = "--click-rank" in args
    args = [arg for arg in args if arg not in ("--load-synthetic", "--click-rank")]
    pending: list[tuple[str, Path]] = []
    if load_synthetic and "--image" in args:
        print("--load-synthetic does not take --image.", file=sys.stderr)
        return 2
    if click_rank:
        args, pending = _take_images(args)
        if not pending:
            print(
                "--click-rank needs at least one --image LABEL PATH.",
                file=sys.stderr,
            )
            return 2
    _install_hooks(load_synthetic=load_synthetic, pending=pending)
    return workbench_main(args)


def _take_images(args: list[str]) -> tuple[list[str], list[tuple[str, Path]]]:
    kept: list[str] = []
    taken: list[tuple[str, Path]] = []
    index = 0
    while index < len(args):
        if args[index] == "--image" and index + 2 < len(args):
            taken.append((args[index + 1], Path(args[index + 2])))
            index += 3
            continue
        kept.append(args[index])
        index += 1
    return kept, taken


def _install_hooks(*, load_synthetic: bool, pending: list[tuple[str, Path]]) -> None:
    original_show = WorkbenchWindow.show
    original_rank = WorkbenchWindow.rank

    def show(self: WorkbenchWindow) -> None:
        original_show(self)
        QTimer.singleShot(_TIMEOUT_MS, _timeout)
        if load_synthetic:
            QTimer.singleShot(0, lambda: _kick_synthetic(self))
        elif pending:
            QTimer.singleShot(0, lambda: _kick_button(self, pending))

    def rank(self: WorkbenchWindow) -> None:
        _connect(self)
        original_rank(self)

    WorkbenchWindow.show = show  # type: ignore[method-assign]
    WorkbenchWindow.rank = rank  # type: ignore[method-assign]


def _kick_synthetic(window: WorkbenchWindow) -> None:
    _connect(window)
    _click(window, "Load synthetic pair")


def _kick_button(window: WorkbenchWindow, pending: list[tuple[str, Path]]) -> None:
    _connect(window)
    for label, path in pending:
        window.add_pool_image(label, path)
    _click(window, "Rank joins")


def _connect(window: WorkbenchWindow) -> None:
    if id(window) in _CONNECTED:
        return
    _CONNECTED.add(id(window))
    window.settled.connect(lambda: _on_settled(window))


def _on_settled(window: WorkbenchWindow) -> None:
    global _FINISHED
    if _FINISHED:
        return
    if window.status_label.text() == _LOADING:
        return
    _FINISHED = True
    print(json.dumps(_capture(window), sort_keys=True), flush=True)
    sys.stdout.flush()
    os._exit(0)


def _timeout() -> None:
    print("rank timed out", file=sys.stderr)
    os._exit(3)


def _capture(window: WorkbenchWindow) -> dict[str, object]:
    lines_before = _lines(window)
    report: dict[str, object] = {
        "banner": window.banner.text(),
        "buttons": sorted(button.text() for button in window.findChildren(QPushButton)),
        "caption": window.caption.text(),
        "code_version": window.code_version.text(),
        "decision_note": window.decision_note.text(),
        "docks": [
            window.fragments_dock.windowTitle(),
            window.joins_dock.windowTitle(),
            window.inspector_dock.windowTitle(),
        ],
        "frame_label": window.frame_label.text(),
        "legend": window.legend.text(),
        "lines_before": lines_before,
        "list_heading": window.list_heading.text(),
        "reminder": window.hypothesis_label.text(),
        "selection_detail": window.selection_detail.text(),
        "status": window.status_label.text(),
        "thread_id": window.last_load_thread_id,
        "title": window.windowTitle(),
        "ui_thread_id": threading.get_ident(),
    }
    if window.status_label.text() != "Ranked hypotheses.":
        report["lines_after_defer"] = lines_before
        report["lines_after_keep"] = lines_before
        report["lines_after_reject"] = lines_before
        report["pixmap_height"] = 0
        report["pixmap_width"] = 0
        report["placement_frame"] = None
        report["status_after_decisions"] = window.status_label.text()
        return report
    _click(window, "Reject hypothesis")
    report["lines_after_reject"] = _lines(window)
    window.hypotheses.setCurrentRow(1)
    _click(window, "Keep as hypothesis")
    report["lines_after_keep"] = _lines(window)
    window.hypotheses.setCurrentRow(2)
    _click(window, "Defer")
    report["lines_after_defer"] = _lines(window)
    report["selection_detail_after_defer"] = window.selection_detail.text()
    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.processEvents()
    pixmap = window.canvas.grab()
    report["pixmap_height"] = pixmap.height()
    report["pixmap_width"] = pixmap.width()
    sketch = window.canvas.sketch()
    report["placement_frame"] = sketch.frame if sketch is not None else None
    report["status_after_decisions"] = window.status_label.text()
    return report


def _lines(window: WorkbenchWindow) -> list[str]:
    return [
        window.hypotheses.item(index).text()
        for index in range(window.hypotheses.count())
    ]


def _click(window: WorkbenchWindow, text: str) -> None:
    matches = [
        button for button in window.findChildren(QPushButton) if button.text() == text
    ]
    if len(matches) != 1:
        print(f"expected one button {text!r}", file=sys.stderr)
        os._exit(4)
    matches[0].click()


if __name__ == "__main__":
    raise SystemExit(main())
