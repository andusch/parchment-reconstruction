"""Workbench Export dialog.

The dialog calls ``prw.export``, the same use case as ``prw export``. It
shows the dry-run list (every file, byte count, and hash), the restriction
note, the coverage, and the actor-omission default, then asks before
writing. Expensive work stays off the Qt UI thread. The default executor
is the Qt thread. ``--executor process`` runs worker job ``export``.

The dialog is created only when the operator opens Export. The default
launch does not show it. Every join is a hypothesis. Rank 1 is not a mate.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from prw.export import ExportRequest
from prw.store import NO_RESTRICTION_NOTE, ProjectStore
from prw.ui.components import (
    BannerCard,
    GhostButton,
    LabeledField,
    MetaLine,
    NoteCard,
    PrimaryButton,
)
from prw.ui.tokens import SPACE
from prw.ui.worker_bridge import WorkerBridge
from prw.worker.jobs import ExportJob, execute_export, params_from_export

LiteralExport = Literal["metadata-only", "audit"]
LiteralCoverage = Literal["all", "top-n"]
LiteralHypothesis = Literal["join", "assembly", "reading"]
LiteralChannel = Literal["physical", "htr", "language"]

STANDING_BANNER = "Every join is a hypothesis. Rank 1 is not a mate."
INCLUDE_ACTOR_STRINGS = "Include actor strings"
ACTOR_INCLUDED_SENTENCE = "This bundle will include actor strings."
OPEN_PROJECT_FIRST = "Open a project before export."
LIST_FILES = "List files"
WRITE_BUNDLE = "Write bundle"
CHOOSE_DESTINATION = "Choose destination"
CLOSE_DIALOG = "Close"
LISTING = "Listing the bundle off the UI thread."
WRITING = "Writing the bundle off the UI thread."
LISTED = "The dry-run list is ready. Confirm before writing."
WRITTEN = "The bundle was written."
ASK_BEFORE_WRITE = "List the files, then confirm before writing."


class _ExportThread(QThread):
    """One export. The UI thread does not enter ``export_bundle``."""

    finished_job = Signal(object)

    def __init__(self, params: dict[str, Any]) -> None:
        super().__init__()
        self._params = params
        self.thread_id = 0

    def run(self) -> None:
        self.thread_id = threading.get_ident()
        try:
            job: object = execute_export(self._params)
        except (OSError, ValueError, RecursionError) as exc:
            job = ExportJob(event="failure", reason=str(exc))
        self.finished_job.emit(job)


class ExportDialog(QDialog):
    """Hidden until View > Export. Dry-run first, then ask before writing."""

    settled = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        executor: str,
    ) -> None:
        super().__init__(parent)
        if executor not in {"thread", "process"}:
            raise ValueError("executor is thread or process.")
        self.setObjectName("exportDialog")
        self.setWindowTitle("Export")
        self._executor = executor
        self._project: ProjectStore | None = None
        self._busy = False
        self._listed = False
        self._pending_write = False
        self._thread: _ExportThread | None = None
        self._bridge: WorkerBridge | None = None
        self.last_thread_id = 0
        self.last_view: dict[str, Any] | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE[3], SPACE[3], SPACE[3], SPACE[3])
        layout.setSpacing(SPACE[1])

        self.banner = BannerCard(STANDING_BANNER)
        self.restriction = NoteCard(NO_RESTRICTION_NOTE)
        self.destination = LabeledField("Destination directory")
        choose = GhostButton(CHOOSE_DESTINATION)
        choose.clicked.connect(self._choose_destination)
        self.export_type = QComboBox()
        self.export_type.addItems(["metadata-only", "audit"])
        self.coverage = QComboBox()
        self.coverage.addItems(["all", "top-n"])
        self.hypothesis_type = QComboBox()
        self.hypothesis_type.addItems(["join", "assembly", "reading"])
        self.channel = QComboBox()
        self.channel.addItems(["physical", "htr", "language"])
        self.top_n = LabeledField("Top N")
        self.top_n.field.setText("10")
        self.include_actors = QCheckBox(INCLUDE_ACTOR_STRINGS)
        self.include_actors.setChecked(False)
        self.actor_warning = MetaLine("")
        self.coverage_line = MetaLine("Coverage: every hypothesis.")
        self.actor_line = MetaLine("actor_strings: omitted")
        self.label_line = MetaLine("non-auditable")
        self.file_list = QPlainTextEdit()
        self.file_list.setReadOnly(True)
        self.file_list.setObjectName("exportFileList")
        self.status = MetaLine(ASK_BEFORE_WRITE)
        self.list_button = PrimaryButton(LIST_FILES)
        self.list_button.clicked.connect(self.list_files)
        self.write_button = GhostButton(WRITE_BUNDLE)
        self.write_button.clicked.connect(self.write_bundle)
        self.write_button.setEnabled(False)
        close = GhostButton(CLOSE_DIALOG)
        close.clicked.connect(self.reject)

        layout.addWidget(self.banner)
        layout.addWidget(self.restriction)
        layout.addWidget(self.destination)
        layout.addWidget(choose)
        layout.addWidget(MetaLine("Export type"))
        layout.addWidget(self.export_type)
        layout.addWidget(MetaLine("Coverage"))
        layout.addWidget(self.coverage)
        layout.addWidget(MetaLine("Hypothesis type"))
        layout.addWidget(self.hypothesis_type)
        layout.addWidget(MetaLine("Channel"))
        layout.addWidget(self.channel)
        layout.addWidget(self.top_n)
        layout.addWidget(self.include_actors)
        layout.addWidget(self.actor_warning)
        layout.addWidget(self.coverage_line)
        layout.addWidget(self.actor_line)
        layout.addWidget(self.label_line)
        layout.addWidget(self.file_list, stretch=1)
        layout.addWidget(self.status)
        layout.addWidget(self.list_button)
        layout.addWidget(self.write_button)
        layout.addWidget(close)

        self.include_actors.toggled.connect(self._on_actor_toggle)
        self.export_type.currentTextChanged.connect(self._invalidate_list)
        self.coverage.currentTextChanged.connect(self._on_coverage)
        self.hypothesis_type.currentTextChanged.connect(self._invalidate_list)
        self.channel.currentTextChanged.connect(self._invalidate_list)
        self.destination.field.textChanged.connect(self._invalidate_list)
        self.top_n.field.textChanged.connect(self._invalidate_list)
        self._on_coverage(self.coverage.currentText())
        self.resize(720, 640)

    def set_project(self, project: ProjectStore | None) -> None:
        """Bind the open project. The restriction note is displayed."""
        self._project = project
        self._show_restriction()
        self._invalidate_list()

    def list_files(self) -> None:
        """Dry-run the same use case as ``prw export --dry-run``."""
        self._start(dry_run=True)

    def write_bundle(self) -> None:
        """Write after the dry-run list. The scholar confirms this step."""
        if not self._listed:
            self.status.setText(ASK_BEFORE_WRITE)
            self.settled.emit()
            return
        self._start(dry_run=False)

    def shutdown(self) -> None:
        """Wait for the export thread, and stop a worker process if one is up."""
        bridge = self._bridge
        if bridge is not None:
            bridge.shutdown()
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.wait()

    def file_lines(self) -> list[str]:
        """The dry-run list as shown, one file per line."""
        text = self.file_list.toPlainText().strip()
        if text == "":
            return []
        return text.splitlines()

    def _choose_destination(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, CHOOSE_DESTINATION)
        if selected == "":
            return
        self.destination.field.setText(selected)

    def _on_actor_toggle(self, checked: bool) -> None:
        if checked:
            self.actor_warning.setText(ACTOR_INCLUDED_SENTENCE)
        else:
            self.actor_warning.setText("")
        self._invalidate_list()

    def _on_coverage(self, mode: str) -> None:
        top = mode == "top-n"
        self.hypothesis_type.setEnabled(top)
        self.channel.setEnabled(top)
        self.top_n.setEnabled(top)
        self._invalidate_list()

    def _invalidate_list(self, *_args: object) -> None:
        self._listed = False
        self.write_button.setEnabled(False)
        self.last_view = None

    def _show_restriction(self) -> None:
        project = self._project
        if project is None:
            self.restriction.setText(NO_RESTRICTION_NOTE)
            return
        row = project.current_restriction_note()
        if row is None:
            self.restriction.setText(NO_RESTRICTION_NOTE)
            return
        note = row.get("note")
        if isinstance(note, str) and note != "":
            self.restriction.setText(note)
            return
        self.restriction.setText(NO_RESTRICTION_NOTE)

    def _start(self, *, dry_run: bool) -> None:
        if self._busy:
            return
        project = self._project
        if project is None:
            self.status.setText(OPEN_PROJECT_FIRST)
            self.settled.emit()
            return
        try:
            request = self._request(project.root, dry_run=dry_run)
        except ValueError as exc:
            self.status.setText(str(exc))
            self.settled.emit()
            return
        params = params_from_export(request)
        self._busy = True
        self._pending_write = not dry_run
        self.list_button.setEnabled(False)
        self.write_button.setEnabled(False)
        self.status.setText(WRITING if not dry_run else LISTING)
        if self._executor == "process":
            self._start_process(params)
            return
        self._start_thread(params)

    def _request(self, project: Path, *, dry_run: bool) -> ExportRequest:
        destination = self.destination.field.text().strip()
        if destination == "":
            raise ValueError("The export destination is required.")
        export_type = self.export_type.currentText()
        coverage = self.coverage.currentText()
        if export_type not in {"metadata-only", "audit"}:
            raise ValueError("Export type is metadata-only or audit.")
        if coverage not in {"all", "top-n"}:
            raise ValueError("Coverage is all or top-n.")
        top_n = None
        typed_hypothesis: LiteralHypothesis | None = None
        typed_channel: LiteralChannel | None = None
        if coverage == "top-n":
            raw_type = self.hypothesis_type.currentText()
            raw_channel = self.channel.currentText()
            if raw_type == "join":
                typed_hypothesis = "join"
            elif raw_type == "assembly":
                typed_hypothesis = "assembly"
            elif raw_type == "reading":
                typed_hypothesis = "reading"
            else:
                raise ValueError("hypothesis_type is join, assembly, or reading.")
            if raw_channel == "physical":
                typed_channel = "physical"
            elif raw_channel == "htr":
                typed_channel = "htr"
            elif raw_channel == "language":
                typed_channel = "language"
            else:
                raise ValueError("channel is physical, htr, or language.")
            text = self.top_n.field.text().strip()
            try:
                top_n = int(text)
            except ValueError as exc:
                raise ValueError("top-n is a positive integer.") from exc
        typed_export: LiteralExport = (
            "audit" if export_type == "audit" else "metadata-only"
        )
        typed_coverage: LiteralCoverage = "top-n" if coverage == "top-n" else "all"
        return ExportRequest(
            project=project,
            out=Path(destination),
            export_type=typed_export,
            coverage=typed_coverage,
            hypothesis_type=typed_hypothesis,
            channel=typed_channel,
            top_n=top_n,
            include_actor_strings=self.include_actors.isChecked(),
            dry_run=dry_run,
        )

    def _start_thread(self, params: dict[str, Any]) -> None:
        thread = _ExportThread(params)
        thread.finished_job.connect(self._on_thread)
        self._thread = thread
        thread.start()

    def _start_process(self, params: dict[str, Any]) -> None:
        if self._bridge is None:
            bridge = WorkerBridge(self)
            bridge.finished.connect(self._on_process)
            self._bridge = bridge
        self._bridge.start_export(params)

    def _on_thread(self, job: object) -> None:
        thread = self._thread
        if thread is not None:
            self.last_thread_id = thread.thread_id
        self._finish(job)

    def _on_process(self, result: object) -> None:
        self._finish(result)

    def _finish(self, job: object) -> None:
        self._busy = False
        self.list_button.setEnabled(True)
        if (
            isinstance(job, ExportJob)
            and job.event == "result"
            and job.view is not None
        ):
            self._show_view(job.view)
            if self._pending_write:
                self.status.setText(WRITTEN)
                self._listed = False
                self.write_button.setEnabled(False)
            else:
                self.status.setText(LISTED)
                self._listed = True
                self.write_button.setEnabled(True)
            self.settled.emit()
            return
        reason = ASK_BEFORE_WRITE
        if isinstance(job, ExportJob) and job.reason is not None:
            reason = job.reason
        elif isinstance(job, ExportJob) and job.event == "cancelled":
            reason = "cancelled"
        self.status.setText(reason)
        self._listed = False
        self.write_button.setEnabled(False)
        self.settled.emit()

    def _show_view(self, view: Mapping[str, Any]) -> None:
        self.last_view = dict(view)
        note = view.get("restriction_note")
        if isinstance(note, str) and note != "":
            self.restriction.setText(note)
        coverage = view.get("coverage")
        if isinstance(coverage, dict) and coverage.get("mode") == "all":
            self.coverage_line.setText("Coverage: every hypothesis.")
        elif isinstance(coverage, dict):
            self.coverage_line.setText(
                "Coverage: top-"
                f"{coverage.get('top_n')} {coverage.get('hypothesis_type')} "
                f"hypotheses on the {coverage.get('channel')} channel; "
                "other hypothesis types stay complete."
            )
        actor = view.get("actor_strings")
        if isinstance(actor, str):
            self.actor_line.setText(f"actor_strings: {actor}")
        label = view.get("label")
        if isinstance(label, str):
            self.label_line.setText(label)
        files = view.get("files")
        lines: list[str] = []
        if isinstance(files, list):
            for item in files:
                if not isinstance(item, dict):
                    continue
                path = item.get("path")
                count = item.get("byte_count")
                digest = item.get("sha256")
                lines.append(f"{path}  {count}  {digest}")
        self.file_list.setPlainText("\n".join(lines))
        sync = view.get("sync")
        if isinstance(sync, list):
            messages = [
                item.get("message")
                for item in sync
                if isinstance(item, dict) and isinstance(item.get("message"), str)
            ]
            if messages:
                self.status.setText(" ".join(str(item) for item in messages))
