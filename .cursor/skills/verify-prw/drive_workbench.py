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
* ``--assemblies`` does the same with the images, then shows the
  Assemblies dock from its View menu action and presses Search assemblies.
  It does not press Rank joins.
* ``--export PROJECT OUT`` opens an existing project, shows the Export
  dialog from the View menu, lists the dry-run files, then writes. It
  does not press Rank joins.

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

from prw.assembly_view import EMPTY_ASSEMBLIES, assembly_row_text
from prw.validation import validation_log_from_records
from prw.workbench_qt import WorkbenchWindow
from prw.workbench_window import main as workbench_main
from prw.worker.jobs import AssembleJob, execute_assemble

_TIMEOUT_MS = 60_000
_LOADING = "Loading the pool off the UI thread."
_CONNECTED: set[int] = set()
_FINISHED = False


def main(argv: Sequence[str] | None = None) -> int:
    """Launch the workbench entry and print one JSON report."""
    args = list(sys.argv[1:] if argv is None else argv)
    load_synthetic = "--load-synthetic" in args
    click_rank = "--click-rank" in args
    assemblies = "--assemblies" in args
    export_project: Path | None = None
    export_out: Path | None = None
    if "--export" in args:
        index = args.index("--export")
        if index + 2 >= len(args):
            print("--export needs PROJECT and OUT.", file=sys.stderr)
            return 2
        export_project = Path(args[index + 1])
        export_out = Path(args[index + 2])
        del args[index : index + 3]
    if assemblies and (load_synthetic or click_rank):
        print(
            "--assemblies does not combine with --load-synthetic or --click-rank.",
            file=sys.stderr,
        )
        return 2
    if export_project is not None and (load_synthetic or click_rank or assemblies):
        print(
            "--export does not combine with --load-synthetic, --click-rank, "
            "or --assemblies.",
            file=sys.stderr,
        )
        return 2
    args = [
        arg
        for arg in args
        if arg not in ("--load-synthetic", "--click-rank", "--assemblies")
    ]
    pending: list[tuple[str, Path]] = []
    if load_synthetic and "--image" in args:
        print("--load-synthetic does not take --image.", file=sys.stderr)
        return 2
    if assemblies or click_rank:
        args, pending = _take_images(args)
        if not pending:
            flag = "--assemblies" if assemblies else "--click-rank"
            print(f"{flag} needs at least one --image LABEL PATH.", file=sys.stderr)
            return 2
    _install_hooks(
        load_synthetic=load_synthetic,
        pending=pending,
        assemblies=assemblies,
        export_project=export_project,
        export_out=export_out,
    )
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


def _install_hooks(
    *,
    load_synthetic: bool,
    pending: list[tuple[str, Path]],
    assemblies: bool,
    export_project: Path | None,
    export_out: Path | None,
) -> None:
    original_show = WorkbenchWindow.show
    original_rank = WorkbenchWindow.rank

    def show(self: WorkbenchWindow) -> None:
        original_show(self)
        QTimer.singleShot(_TIMEOUT_MS, _timeout)
        if load_synthetic:
            QTimer.singleShot(0, lambda: _kick_synthetic(self))
        elif assemblies:
            QTimer.singleShot(0, lambda: _kick_assemblies(self, pending))
        elif export_project is not None and export_out is not None:
            QTimer.singleShot(0, lambda: _kick_export(self, export_project, export_out))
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


def _kick_assemblies(window: WorkbenchWindow, pending: list[tuple[str, Path]]) -> None:
    visible_before = window.assemblies_dock.isVisible()
    listed = _view_lists_assemblies(window)
    for label, path in pending:
        window.add_pool_image(label, path)
    window.minimum_edge.setText("6")
    window.assemblies_dock.set_search(
        pixels_per_mm=10,
        uncertainty=0.1,
        min_width_mm=0,
        max_width_mm=1000,
        min_height_mm=0,
        max_height_mm=1000,
        n=2,
        translation_tolerance_mm=1,
        rotation_tolerance_radians=1,
    )
    window.assemblies_dock.settled.connect(
        lambda: _on_assemblies(window, visible_before, listed)
    )
    window.assemblies_dock.toggleViewAction().trigger()
    _click(window, "Search assemblies")


def _view_lists_assemblies(window: WorkbenchWindow) -> bool:
    for action in window.menuBar().actions():
        menu = action.menu()
        if menu is None:
            continue
        if menu.title().replace("&", "") != "View":
            continue
        return any(item.text() == "Assemblies" for item in menu.actions())
    return False


def _kick_export(window: WorkbenchWindow, project: Path, out: Path) -> None:
    visible_before = window.export_dialog_visible()
    window.open_project_at(project, create=False)
    window.open_export_dialog()
    dialog = window._export_dialog
    if dialog is None:
        print("Export dialog did not open.", file=sys.stderr)
        os._exit(4)
    dialog.destination.field.setText(str(out))
    dialog.settled.connect(lambda: _on_export_listed(window, visible_before, out))
    dialog.list_files()


def _on_export_listed(window: WorkbenchWindow, visible_before: bool, out: Path) -> None:
    dialog = window._export_dialog
    if dialog is None:
        print("Export dialog did not open.", file=sys.stderr)
        os._exit(4)
    if dialog.status.text().startswith("Listing "):
        return
    if dialog.status.text() != "The dry-run list is ready. Confirm before writing.":
        print(dialog.status.text(), file=sys.stderr)
        os._exit(4)
    listed = {
        "actor_line": dialog.actor_line.text(),
        "banner": dialog.banner.text(),
        "coverage": dialog.coverage_line.text(),
        "export_visible": window.export_dialog_visible(),
        "export_visible_before": visible_before,
        "file_lines": dialog.file_lines(),
        "include_actors": dialog.include_actors.isChecked(),
        "label": dialog.label_line.text(),
        "restriction": dialog.restriction.text(),
        "status_listed": dialog.status.text(),
        "thread_id": dialog.last_thread_id,
        "wrote_before_confirm": out.exists(),
    }
    dialog.settled.disconnect()
    dialog.settled.connect(lambda: _on_export_written(window, listed, out))
    dialog.write_bundle()


def _on_export_written(
    window: WorkbenchWindow, listed: dict[str, object], out: Path
) -> None:
    global _FINISHED
    if _FINISHED:
        return
    dialog = window._export_dialog
    if dialog is None:
        print("Export dialog did not open.", file=sys.stderr)
        os._exit(4)
    if dialog.status.text().startswith("Writing "):
        return
    _FINISHED = True
    report = {
        **listed,
        "bundle_manifest": (out / "bundle_manifest.json").is_file(),
        "buttons": sorted(button.text() for button in window.findChildren(QPushButton)),
        "docks": [
            window.fragments_dock.windowTitle(),
            window.joins_dock.windowTitle(),
            window.inspector_dock.windowTitle(),
        ],
        "readme_has_banner": (
            (out / "README").is_file()
            and "Every join is a hypothesis. Rank 1 is not a mate."
            in (out / "README").read_text(encoding="utf-8")
        ),
        "reminder": window.hypothesis_label.text(),
        "sources_exist": (out / "sources").exists(),
        "status_after_write": dialog.status.text(),
        "ui_thread_id": threading.get_ident(),
    }
    print(json.dumps(report, sort_keys=True), flush=True)
    sys.stdout.flush()
    os._exit(0)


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


def _on_assemblies(window: WorkbenchWindow, visible_before: bool, listed: bool) -> None:
    global _FINISHED
    if _FINISHED:
        return
    if window.assemblies_dock.status.text().startswith("Searching "):
        return
    _FINISHED = True
    lines = _assembly_lines(window)
    params = window.assemblies_dock.last_params
    expected = execute_assemble(params) if params is not None else None
    expected_lines = _expected_assembly_lines(expected)
    page = window.canvas.page_frame()
    app = QApplication.instance()
    if isinstance(app, QApplication):
        window.canvas.home_view()
        app.processEvents()
    before = window.canvas.grab().toImage()
    window.canvas.set_layer_visible("assemblies", False)
    if isinstance(app, QApplication):
        app.processEvents()
    after = window.canvas.grab().toImage()
    changed = sum(
        1
        for y_coord in range(min(before.height(), after.height()))
        for x_coord in range(min(before.width(), after.width()))
        if before.pixel(x_coord, y_coord) != after.pixel(x_coord, y_coord)
    )
    report: dict[str, object] = {
        "assemblies_dock": window.assemblies_dock.windowTitle(),
        "assemblies_visible": window.assemblies_dock.isVisible(),
        "assemblies_visible_before": visible_before,
        "assembly_detail": window.assemblies_dock.detail.text(),
        "assembly_frame": None if page is None else page.frame,
        "assembly_heading": window.assemblies_dock.list_heading.text(),
        "assembly_lines": lines,
        "assembly_prior": window.assemblies_dock.prior.text(),
        "assembly_reminder": window.assemblies_dock.reminder.text(),
        "assembly_status": window.assemblies_dock.status.text(),
        "assembly_thread_id": window.assemblies_dock.last_thread_id,
        "buttons": sorted(button.text() for button in window.findChildren(QPushButton)),
        "docks": [
            window.fragments_dock.windowTitle(),
            window.joins_dock.windowTitle(),
            window.inspector_dock.windowTitle(),
        ],
        "docks_visible": [
            window.fragments_dock.isVisible(),
            window.joins_dock.isVisible(),
            window.inspector_dock.isVisible(),
        ],
        "hiding_assemblies_repaints": changed > 0,
        "lines_match_search": lines == expected_lines,
        "reminder": window.hypothesis_label.text(),
        "status": window.status_label.text(),
        "ui_thread_id": threading.get_ident(),
        "view_menu_lists_assemblies": listed,
    }
    print(json.dumps(report, sort_keys=True), flush=True)
    sys.stdout.flush()
    os._exit(0)


def _expected_assembly_lines(job: AssembleJob | None) -> list[str] | None:
    """Lines the dock shows for a finished search, including contested."""
    if job is None or job.event != "result":
        return None
    if not job.rows:
        return [EMPTY_ASSEMBLIES]
    log = validation_log_from_records(job.records)
    return [
        assembly_row_text(
            row,
            status=log.current_status(row.assembly_id),
            decision=None,
        )
        for row in job.rows
    ]


def _assembly_lines(window: WorkbenchWindow) -> list[str]:
    return [
        window.assemblies_dock.hypotheses.item(index).text()
        for index in range(window.assemblies_dock.hypotheses.count())
    ]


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
        "export_dialog_visible": window.export_dialog_visible(),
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
