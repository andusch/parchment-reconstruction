"""Readings dock.

The dock lists the readings stored for one fragment. Each row shows the
anchor, the line, the text, class ``interpretation``, the producer, the
text status, and a validation word when a decision exists. Readings are
unranked. Recording a human reading appends a row. Accept, reject, and
defer append a validation decision and leave the reading's class, producer,
and text status in place. A correction is a new row. The earlier reading
stays.

The dock is hidden until the View menu shows it. Draw lines and
Recognize lines stay off until the operator turns drawing on. Recognition
runs on a worker thread or a worker process, not on the Qt UI thread. A
model download starts only after the operator confirms it.
"""

from __future__ import annotations

import os
import tempfile
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDockWidget,
    QListWidgetItem,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from prw.drawn_lines import (
    CANCEL_RECOGNITION,
    CANCEL_REQUESTED,
    CROP_PROGRESS,
    DOWNLOAD_MODEL,
    DRAW_LINES,
    FETCH_DECLINED,
    FETCH_DONE,
    FINISH_LINE,
    LINE_CAPTION,
    NEEDS_MEASURED_SCALE,
    NO_LINES,
    NO_MODEL,
    NO_POOL,
    ONE_FRAGMENT,
    RECOGNITION_CANCELLED,
    RECOGNIZE_LINES,
    RECOGNIZE_PROGRESS,
    HandDrawnLine,
    commit_line_records,
    recognize_params,
)
from prw.model_cache import cache_status, resolve_cache_dir
from prw.reading_log import (
    commit_human_reading,
    grapheme_inputs,
    load_reading_rows,
    parse_ink_region,
)
from prw.readings_view import ReadingRow, readings_heading
from prw.review import LOCAL_OPERATOR
from prw.schema import StoreError
from prw.segment import pool_project_id
from prw.store import ProjectStore
from prw.syncroot import current_platform, detect, warning_message
from prw.ui.components import (
    DangerButton,
    FragmentCanvas,
    GhostButton,
    HypothesisList,
    LabeledField,
    ListHeading,
    MetaLine,
    NoteCard,
    Panel,
    PrimaryButton,
)
from prw.ui.tokens import SPACE
from prw.ui.worker_bridge import WorkerBridge
from prw.validation import commit_validation, load_validation_log
from prw.worker.jobs import RecognizeJob, execute_recognize
from prw.worker_client import WorkerResult

type Predictor = Callable[[bytes, Path], str]
type Fetch = Callable[[Path, str], object]

OPEN_PROJECT = "Open a project before recording a reading."
SELECT_FRAGMENT = "Select a fragment."
SELECT_READING = "Select a reading."
SELECT_CORRECTION = "Select the reading this one corrects. The earlier reading stays."
NO_READINGS = "No reading is recorded for this fragment."
DECISION_RECORDED = (
    "Recorded a validation decision. The reading stays an interpretation."
)
FRAME_UUID = "The frame id is a UUID."
LINE_UUID = "The line id is a UUID."


class _RecognizeThread(QThread):
    """One line recognition. The UI thread does not enter ``recognize_lines``."""

    finished_job = Signal(object)
    stage = Signal(str)

    def __init__(
        self,
        params: dict[str, Any],
        *,
        predict: Predictor | None,
        runtime_version: str | None,
        cancel: threading.Event,
    ) -> None:
        super().__init__()
        self._params = params
        self._predict = predict
        self._runtime_version = runtime_version
        self._cancel = cancel
        self.thread_id = 0

    def run(self) -> None:
        self.thread_id = threading.get_ident()
        try:
            job: object = execute_recognize(
                self._params,
                should_cancel=self._cancel.is_set,
                on_stage=self.stage.emit,
                predict=self._predict,
                runtime_version=self._runtime_version,
            )
        except Exception as exc:
            job = RecognizeJob(event="failure", reason=f"{type(exc).__name__}: {exc}")
        self.finished_job.emit(job)


class _FetchThread(QThread):
    """One confirmed model fetch. The UI thread does not open the connection."""

    finished_fetch = Signal(object)

    def __init__(self, cache: Path, code_version: str, fetch: Fetch) -> None:
        super().__init__()
        self._cache = cache
        self._code_version = code_version
        self._fetch = fetch

    def run(self) -> None:
        try:
            result: object = self._fetch(self._cache, self._code_version)
        except Exception as exc:
            result = exc
        self.finished_fetch.emit(result)


class ReadingsDock(QDockWidget):
    """Hidden until the View menu shows it. A write is one stored row."""

    settled = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        session_id: str,
        executor: str = "thread",
    ) -> None:
        super().__init__("Readings", parent)
        if not isinstance(session_id, str) or session_id.strip() == "":
            raise ValueError("session_id is required.")
        if executor not in {"thread", "process"}:
            raise ValueError("executor is thread or process.")
        self.setObjectName("readingsDock")
        self._session_id = session_id
        self._executor = executor
        self._project: ProjectStore | None = None
        self._rows: tuple[ReadingRow, ...] = ()
        self._canvas: FragmentCanvas | None = None
        self._code_version: Callable[[], str] = lambda: "0.0.0"
        self._cache = resolve_cache_dir(
            None,
            home=Path.home(),
            env=os.environ,
            platform=current_platform(),
        )
        self._model_override: Path | None = None
        self._predict: Predictor | None = None
        self._runtime: str | None = None
        self._fetch: Fetch = _default_fetch
        self._busy = False
        self._cancel = threading.Event()
        self._thread: _RecognizeThread | None = None
        self._fetch_thread: _FetchThread | None = None
        self._bridge: WorkerBridge | None = None
        self.last_thread_id = 0
        self.stages: list[str] = []

        self.reminder = NoteCard(readings_heading())
        self.model_note = NoteCard(NO_MODEL)
        self.model_note.setObjectName("modelNote")
        self.model_note.setWordWrap(True)
        self.line_caption = NoteCard(LINE_CAPTION)
        self.line_caption.setWordWrap(True)
        self.draw_lines = QCheckBox(DRAW_LINES)
        self.draw_lines.setObjectName("drawLines")
        self.draw_lines.setChecked(False)
        self.draw_lines.toggled.connect(self._on_draw_toggled)
        self.half_height = LabeledField("Line half-height, millimetres")
        self.half_height.setObjectName("lineHalfHeight")
        self.half_height.field.setText("1")
        self.half_height.field.editingFinished.connect(self._apply_half_height)
        self.finish_button = GhostButton(FINISH_LINE)
        self.finish_button.setObjectName("finishLine")
        self.finish_button.clicked.connect(self.finish_line)
        self.recognize_button = PrimaryButton(RECOGNIZE_LINES)
        self.recognize_button.setObjectName("recognizeLines")
        self.recognize_button.clicked.connect(self.recognize)
        self.cancel_button = DangerButton(CANCEL_RECOGNITION)
        self.cancel_button.setObjectName("cancelRecognition")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_recognition)
        self.download_button = GhostButton(DOWNLOAD_MODEL)
        self.download_button.setObjectName("downloadModel")
        self.download_button.clicked.connect(self.request_download)
        self.fragment_field = LabeledField("Fragment", "fragment id")
        self.fragment_field.setObjectName("readingFragment")
        self.fragment_field.field.editingFinished.connect(self.load_fragment)
        self.script_field = LabeledField("Script")
        self.script_field.setObjectName("readingScript")
        self.script_field.field.setText("Grek")
        self.language_field = LabeledField("Language")
        self.language_field.setObjectName("readingLanguage")
        self.language_field.field.setText("grc")
        self.frame_field = LabeledField("Frame", "ink-region frame id")
        self.frame_field.setObjectName("readingFrame")
        self.line_field = LabeledField("Line", "optional line id")
        self.line_field.setObjectName("readingLine")
        self.ink_field = LabeledField("Ink region", "x,y;x,y;x,y")
        self.ink_field.setObjectName("readingInk")
        self.text_field = LabeledField("Reading")
        self.text_field.setObjectName("readingText")
        self.unclear = QCheckBox("Mark graphemes unclear")
        self.unclear.setObjectName("markGraphemesUnclear")
        self.corrects = QCheckBox("Correct the selected reading")
        self.corrects.setObjectName("correctSelectedReading")
        self.record_button = PrimaryButton("Record human reading")
        self.record_button.clicked.connect(self.record)
        self.accept_button = GhostButton("Accept reading")
        self.accept_button.clicked.connect(lambda: self.decide("accept"))
        self.reject_button = DangerButton("Reject reading")
        self.reject_button.clicked.connect(lambda: self.decide("reject"))
        self.defer_button = GhostButton("Defer reading")
        self.defer_button.clicked.connect(lambda: self.decide("defer"))
        self.list_heading = ListHeading(readings_heading())
        self.hypotheses = HypothesisList()
        self.hypotheses.setObjectName("readingList")
        self.hypotheses.currentItemChanged.connect(self._on_selected)
        self.detail = MetaLine(readings_heading())
        self.detail.setWordWrap(True)
        self.status = MetaLine(OPEN_PROJECT)
        self.status.setWordWrap(True)

        panel = Panel("Readings")
        panel.add(self.reminder)
        panel.add(self.model_note)
        panel.add(self.line_caption)
        panel.add(self.draw_lines)
        panel.add(self.half_height)
        panel.add(self.finish_button)
        panel.add_row(self.recognize_button, self.cancel_button)
        panel.add(self.download_button)
        panel.add(self.fragment_field)
        panel.add(self.script_field)
        panel.add(self.language_field)
        panel.add(self.frame_field)
        panel.add(self.line_field)
        panel.add(self.ink_field)
        panel.add(self.text_field)
        panel.add(self.unclear)
        panel.add(self.corrects)
        panel.add(self.record_button)
        panel.add_row(self.accept_button, self.reject_button, self.defer_button)
        panel.add(self.list_heading)
        panel.add(self.hypotheses, stretch=1)
        panel.add(self.detail)
        panel.add(self.status)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(SPACE[1], SPACE[1], SPACE[1], SPACE[1])
        layout.setSpacing(SPACE[1])
        layout.addWidget(panel, stretch=1)
        self.setWidget(body)
        self._refresh_model_note()

    def bind_canvas(
        self, canvas: FragmentCanvas, *, code_version: Callable[[], str]
    ) -> None:
        """Connect drawing to ``canvas``. The checkbox starts unchecked."""
        if not isinstance(canvas, FragmentCanvas):
            raise TypeError("Lines are drawn on the fragment canvas.")
        self._canvas = canvas
        self._code_version = code_version
        canvas.line_drawn.connect(self._on_line_drawn)
        canvas.draw_notice.connect(self.status.setText)
        self._apply_half_height()

    def set_model_cache(self, cache: Path) -> None:
        """Read model status from ``cache``. This does not fetch."""
        if not isinstance(cache, Path):
            raise TypeError("The model cache is a directory path.")
        self._cache = cache
        self._refresh_model_note()

    def set_model_path(self, path: Path | None) -> None:
        """Use a local weight file. ``None`` uses the cache status."""
        if path is not None and not isinstance(path, Path):
            raise TypeError("The model path is a local path.")
        self._model_override = path

    def set_predictor(
        self, predict: Predictor | None, runtime_version: str | None
    ) -> None:
        """Inject the line predictor. Production leaves both unset."""
        self._predict = predict
        self._runtime = runtime_version

    def set_fetch(self, fetch: Fetch) -> None:
        """Inject the fetch used after the operator confirms a download."""
        self._fetch = fetch

    def shutdown(self) -> None:
        """Wait for recognition, and stop a worker process if one is up."""
        self._cancel.set()
        bridge = self._bridge
        if bridge is not None:
            bridge.shutdown()
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.wait()
        fetch = self._fetch_thread
        if fetch is not None and fetch.isRunning():
            fetch.wait()

    def set_project(self, store: ProjectStore | None) -> None:
        """Load rows from ``store``. ``None`` clears the list."""
        if store is not None and not isinstance(store, ProjectStore):
            raise TypeError("A reading is read from a ProjectStore.")
        self._project = store
        if store is None:
            self._rows = ()
            self._fill_rows()
            self.status.setText(OPEN_PROJECT)
            return
        self.load_fragment()

    def load_fragment(self) -> None:
        """List the readings stored for the fragment id in the field."""
        fragment_id = self._optional_uuid(self.fragment_field.field.text())
        if fragment_id is None:
            self._rows = ()
            self._fill_rows()
            self.status.setText(SELECT_FRAGMENT)
            return
        self._reload(fragment_id, select=None, status=None)

    def record(self) -> None:
        """Append a human reading for the fragment. The earlier rows stay."""
        project = self._project
        if project is None:
            self.status.setText(OPEN_PROJECT)
            return
        fragment_id = self._optional_uuid(self.fragment_field.field.text())
        if fragment_id is None:
            self.status.setText(SELECT_FRAGMENT)
            return
        frame_id = self._optional_uuid(self.frame_field.field.text())
        if frame_id is None:
            self.status.setText(FRAME_UUID)
            return
        line_text = self.line_field.field.text().strip()
        text_line_id: uuid.UUID | None
        if line_text == "":
            text_line_id = None
        else:
            text_line_id = self._optional_uuid(line_text)
            if text_line_id is None:
                self.status.setText(LINE_UUID)
                return
        supersedes_id: uuid.UUID | None = None
        if self.corrects.isChecked():
            selected = self._selected()
            if selected is None:
                self.status.setText(SELECT_CORRECTION)
                return
            supersedes_id = selected.reading_id
        try:
            region = parse_ink_region(self.ink_field.field.text().strip())
            status = "unclear" if self.unclear.isChecked() else "human_read"
            graphemes = grapheme_inputs(self.text_field.field.text(), status, region)
            reading = commit_human_reading(
                project,
                anchor_id=fragment_id,
                script=self.script_field.field.text(),
                language=self.language_field.field.text(),
                session_id=self._session_id,
                frame_id=frame_id,
                graphemes=graphemes,
                supersedes_id=supersedes_id,
                text_line_id=text_line_id,
                recorded_at=_utc_now(),
                actor=LOCAL_OPERATOR,
            )
        except (StoreError, ValueError, TypeError) as exc:
            self.status.setText(str(exc))
            return
        self._reload(fragment_id, select=reading.id, status=None)
        shown = self._selected()
        if shown is not None:
            self.status.setText(shown.line())

    def decide(self, decision: str) -> None:
        """Append accept, reject, or defer. The reading row is not rewritten."""
        project = self._project
        if project is None:
            self.status.setText(OPEN_PROJECT)
            return
        selected = self._selected()
        if selected is None:
            self.status.setText(SELECT_READING)
            return
        fragment_id = selected.anchor_id
        try:
            result = load_validation_log(project).decide(
                selected.reading_id,
                decision,
                actor=LOCAL_OPERATOR,
                decided_at=_utc_now(),
            )
            commit_validation(project, result)
        except (StoreError, ValueError, TypeError) as exc:
            self.status.setText(str(exc))
            return
        self._reload(fragment_id, select=selected.reading_id, status=DECISION_RECORDED)

    def _reload(
        self,
        fragment_id: uuid.UUID,
        *,
        select: uuid.UUID | None,
        status: str | None,
    ) -> None:
        project = self._project
        if project is None:
            self.status.setText(OPEN_PROJECT)
            return
        try:
            self._rows = load_reading_rows(project, fragment_id)
        except (StoreError, ValueError, TypeError) as exc:
            self._rows = ()
            self._fill_rows()
            self.status.setText(str(exc))
            return
        self._fill_rows()
        if select is not None:
            self._select(select)
        if status is not None:
            self.status.setText(status)
            return
        if self._rows:
            self.status.setText(readings_heading())
            return
        self.status.setText(NO_READINGS)

    def _fill_rows(self) -> None:
        self.hypotheses.blockSignals(True)
        self.hypotheses.clear()
        for row in self._rows:
            item = QListWidgetItem(row.line())
            item.setData(Qt.ItemDataRole.UserRole, str(row.reading_id))
            self.hypotheses.addItem(item)
        self.hypotheses.blockSignals(False)
        if self.hypotheses.currentItem() is None:
            self.detail.setText(readings_heading())

    def _select(self, row_id: uuid.UUID) -> None:
        token = str(row_id)
        for index in range(self.hypotheses.count()):
            item = self.hypotheses.item(index)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == token:
                self.hypotheses.setCurrentRow(index)
                return

    def _on_selected(self) -> None:
        row = self._selected()
        if row is None:
            self.detail.setText(readings_heading())
            return
        text = row.line()
        if row.supersedes_id is not None:
            text = f"{text}  Corrects {row.supersedes_id}. The earlier reading stays."
        self.detail.setText(text)

    def _selected(self) -> ReadingRow | None:
        item = self.hypotheses.currentItem()
        if item is None:
            return None
        token = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(token, str):
            return None
        try:
            row_id = uuid.UUID(token)
        except ValueError:
            return None
        for row in self._rows:
            if row.reading_id == row_id:
                return row
        return None

    def _on_draw_toggled(self, enabled: bool) -> None:
        canvas = self._canvas
        if canvas is None:
            return
        canvas.set_draw_lines(enabled)
        self._apply_half_height()

    def _apply_half_height(self) -> None:
        canvas = self._canvas
        if canvas is None:
            return
        try:
            canvas.set_line_half_height(float(self.half_height.field.text().strip()))
        except (TypeError, ValueError) as exc:
            self.status.setText(str(exc))

    def _on_line_drawn(self, line: object) -> None:
        if not isinstance(line, HandDrawnLine):
            return
        self.fragment_field.field.setText(str(line.fragment_id))
        if self._project is not None:
            self._reload(line.fragment_id, select=None, status=LINE_CAPTION)
            return
        self.status.setText(LINE_CAPTION)

    def finish_line(self) -> None:
        """Commit the stroke on the canvas. Drawing stays opt-in."""
        canvas = self._canvas
        if canvas is None or not canvas.draw_lines():
            self.status.setText(f"{DRAW_LINES} is off.")
            return
        canvas.commit_stroke()

    def request_download(self) -> None:
        """Ask before any fetch. Declining leaves the cache unchanged."""
        answer = QMessageBox.question(
            self,
            "Download model",
            NO_MODEL,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        self.confirm_fetch(answer == QMessageBox.StandardButton.Yes)

    def confirm_fetch(self, accepted: bool) -> None:
        """Start a fetch only when ``accepted`` is true."""
        if not accepted:
            self.status.setText(FETCH_DECLINED)
            return
        match = detect(
            self._cache,
            home=Path.home(),
            env=os.environ,
            platform=current_platform(),
        )
        if match is not None:
            self.status.setText(warning_message(match))
        code_version = self._code_version().strip() or "0.0.0"
        thread = _FetchThread(self._cache, code_version, self._fetch)
        self._fetch_thread = thread
        thread.finished_fetch.connect(self._on_fetch)
        thread.start()

    def _on_fetch(self, result: object) -> None:
        if isinstance(result, Exception):
            self.status.setText(f"{type(result).__name__}: {result}")
            return
        self._refresh_model_note()
        self.status.setText(FETCH_DONE)

    def recognize(self) -> None:
        """Crop the drawn lines and recognize each crop off the UI thread."""
        if self._busy:
            return
        if self._project is None:
            self.status.setText(OPEN_PROJECT)
            return
        canvas = self._canvas
        if canvas is None:
            self.status.setText(NO_POOL)
            return
        load = canvas.load()
        if load is None:
            self.status.setText(NO_POOL)
            return
        pixels_per_mm = load.pixels_per_mm
        uncertainty = load.request.uncertainty
        if (
            load.frame != "fragment_local_mm"
            or pixels_per_mm is None
            or uncertainty is None
        ):
            self.status.setText(NEEDS_MEASURED_SCALE)
            return
        lines = self._selected_lines(canvas.drawn_lines())
        if not lines:
            return
        model = self._model_path()
        if model is None:
            self.status.setText(NO_MODEL)
            return
        try:
            params = recognize_params(
                image_path=load.raster(lines[0].label).path,
                lines=lines,
                foreground_threshold=load.request.foreground_threshold,
                pixels_per_mm=pixels_per_mm,
                uncertainty=uncertainty,
                operator_id=LOCAL_OPERATOR,
                session_id=self._session_id,
                model_path=model,
                code_version=load.request.code_version,
                recorded_at=_utc_now(),
                derivative_dir=Path(tempfile.mkdtemp(prefix="prw-line-crops-")),
                script=self.script_field.field.text(),
                language=self.language_field.field.text(),
                project_id=pool_project_id(lines[0].label),
            )
        except (OSError, ValueError, TypeError) as exc:
            self.status.setText(str(exc))
            return
        self._busy = True
        self._cancel = threading.Event()
        self.stages = []
        self._set_running(True)
        if self._predict is not None or self._executor == "thread":
            self._start_thread(params)
            return
        self._start_process(params)

    def cancel_recognition(self) -> None:
        """Ask the worker to stop between lines."""
        self._cancel.set()
        bridge = self._bridge
        if bridge is not None and bridge.is_running():
            bridge.cancel()
        self.status.setText(CANCEL_REQUESTED)

    def _selected_lines(
        self, lines: tuple[HandDrawnLine, ...]
    ) -> tuple[HandDrawnLine, ...]:
        if not lines:
            self.status.setText(NO_LINES)
            return ()
        text = self.fragment_field.field.text().strip()
        if text == "":
            chosen = lines
        else:
            fragment_id = self._optional_uuid(text)
            if fragment_id is None:
                self.status.setText(LINE_UUID)
                return ()
            chosen = tuple(line for line in lines if line.fragment_id == fragment_id)
        if not chosen:
            self.status.setText(NO_LINES)
            return ()
        if len({line.fragment_id for line in chosen}) != 1:
            self.status.setText(ONE_FRAGMENT)
            return ()
        return chosen

    def _model_path(self) -> Path | None:
        if self._model_override is not None:
            return self._model_override
        status = cache_status(self._cache)
        if status.present:
            return status.path
        return None

    def _start_thread(self, params: dict[str, Any]) -> None:
        thread = _RecognizeThread(
            params,
            predict=self._predict,
            runtime_version=self._runtime,
            cancel=self._cancel,
        )
        self._thread = thread
        thread.stage.connect(self._on_stage)
        thread.finished_job.connect(self._on_thread)
        thread.start()

    def _start_process(self, params: dict[str, Any]) -> None:
        bridge = WorkerBridge(self)
        self._bridge = bridge
        bridge.progress.connect(self._on_stage)
        bridge.finished.connect(self._on_process)
        bridge.start_recognize(params)

    def _on_stage(self, stage: str) -> None:
        self.stages.append(stage)
        if stage == "crop":
            self.status.setText(CROP_PROGRESS)
            return
        if stage == "recognize":
            self.status.setText(RECOGNIZE_PROGRESS)
            return
        self.status.setText(stage)

    def _on_thread(self, job: object) -> None:
        thread = self._thread
        if thread is not None:
            self.last_thread_id = thread.thread_id
        self._finish(job)

    def _on_process(self, result: object) -> None:
        self._finish(result)

    def _finish(self, result: object) -> None:
        self._busy = False
        self._set_running(False)
        if isinstance(result, WorkerResult):
            self.status.setText(result.reason or "Recognition failed.")
            self.settled.emit()
            return
        if not isinstance(result, RecognizeJob):
            self.status.setText("Recognition returned an unknown record.")
            self.settled.emit()
            return
        self._apply(result)
        self.settled.emit()

    def _apply(self, job: RecognizeJob) -> None:
        project = self._project
        fragment_id = self._optional_uuid(self.fragment_field.field.text())
        if project is not None and job.records:
            try:
                commit_line_records(project, job.records)
            except (StoreError, ValueError, TypeError) as exc:
                self.status.setText(str(exc))
                return
        if fragment_id is not None and project is not None:
            self._reload(fragment_id, select=None, status=None)
        if job.event == "cancelled":
            self.status.setText(RECOGNITION_CANCELLED)
            return
        if job.event == "failure":
            self.status.setText(job.reason or "Recognition failed.")
            return
        label = ""
        if job.view is not None and isinstance(job.view.get("model_label"), str):
            label = str(job.view["model_label"])
        self.status.setText(f"{readings_heading()} {label}".strip())

    def _set_running(self, running: bool) -> None:
        self.recognize_button.setEnabled(not running)
        self.cancel_button.setEnabled(running)
        self.download_button.setEnabled(not running)

    def _refresh_model_note(self) -> None:
        status = cache_status(self._cache)
        text = f"Model cache: {status.label}." if status.present else NO_MODEL
        match = detect(
            self._cache,
            home=Path.home(),
            env=os.environ,
            platform=current_platform(),
        )
        if match is not None:
            text = f"{text} {warning_message(match)}"
        self.model_note.setText(text)

    def _optional_uuid(self, text: str) -> uuid.UUID | None:
        token = text.strip()
        if token == "":
            return None
        try:
            return uuid.UUID(token)
        except ValueError:
            return None


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_fetch(cache: Path, code_version: str) -> object:
    from prw.model_fetch import fetch_model

    return fetch_model(cache, code_version=code_version)
