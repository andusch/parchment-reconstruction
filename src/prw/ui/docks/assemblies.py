"""Assemblies dock.

The dock asks for a measured scale, a page-size prior, and N, then runs
the same ``assemble`` job as the worker. The list is the physical order.
Every row is a hypothesis. Rank 1 is not the page.

Accept, reject, and defer append a validation decision on the selected
assembly. Accept is refused when a contained join is rejected. Rejecting
a contained join appends ``contested`` on every assembly that lists it.
The hypothesis row is not rewritten.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QDockWidget, QListWidgetItem, QVBoxLayout, QWidget

from prw.assembly_run import AssemblyRequest
from prw.assembly_view import (
    ACCEPT_ASSEMBLY,
    ASSEMBLY_ACCEPTED,
    ASSEMBLY_DEFERRED,
    ASSEMBLY_REJECTED,
    ASSEMBLY_REMINDER,
    CONTAINED_JOIN_REJECTED,
    DEFER_ASSEMBLY,
    EMPTY_ASSEMBLIES,
    NO_CONTAINED_JOIN,
    PAGE_PRIOR,
    REJECT_ASSEMBLY,
    REJECT_CONTAINED_JOIN,
    SELECT_ASSEMBLY,
    AssemblyPool,
    AssemblyRow,
    PageBounds,
    assembly_detail_text,
    assembly_list_heading,
    assembly_row_text,
    sketch_for,
)
from prw.review import DECISION_NOTE, LOCAL_OPERATOR
from prw.ui.components import (
    DangerButton,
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
from prw.validation import (
    AssemblyAcceptanceBlocked,
    ValidationLog,
    validation_log_from_records,
)
from prw.worker.jobs import (
    AssembleJob,
    execute_assemble,
    params_from_assembly,
    validate_assembly_request,
)
from prw.worker_client import WorkerResult

REFUSE_LABEL = "A BenchmarkLabel join file is not an assembly-search path."


class _AssembleThread(QThread):
    """One assembly search. The UI thread does not enter ``run_assembly``."""

    finished_job = Signal(object)

    def __init__(self, params: dict[str, Any]) -> None:
        super().__init__()
        self._params = params
        self.thread_id = 0

    def run(self) -> None:
        self.thread_id = threading.get_ident()
        try:
            job: object = execute_assemble(self._params)
        except (OSError, ValueError, RecursionError) as exc:
            job = AssembleJob(event="failure", reason=str(exc))
        self.finished_job.emit(job)


class AssembliesDock(QDockWidget):
    """Hidden until the View menu shows it. The search stays off the UI thread."""

    page_selected = Signal(object)
    settled = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        executor: str,
        pool: Callable[[], AssemblyPool],
    ) -> None:
        super().__init__("Assemblies", parent)
        if executor not in {"thread", "process"}:
            raise ValueError("executor is thread or process.")
        self.setObjectName("assembliesDock")
        self._executor = executor
        self._pool = pool
        self._busy = False
        self._rows: tuple[AssemblyRow, ...] = ()
        self._page: PageBounds | None = None
        self._log: ValidationLog | None = None
        self._thread: _AssembleThread | None = None
        self._bridge: WorkerBridge | None = None
        self.last_thread_id = 0
        self.last_params: dict[str, Any] | None = None

        self.reminder = NoteCard(ASSEMBLY_REMINDER)
        self.prior = NoteCard(PAGE_PRIOR)
        self.pixels_per_mm = _field("Pixels per millimetre")
        self.uncertainty = _field("Scale uncertainty")
        self.min_width = _field("Page width minimum, millimetres")
        self.max_width = _field("Page width maximum, millimetres")
        self.min_height = _field("Page height minimum, millimetres")
        self.max_height = _field("Page height maximum, millimetres")
        self.n_field = _field("N")
        self.translation = _field("Translation tolerance, millimetres")
        self.translation.field.setText("1")
        self.rotation = _field("Rotation tolerance, radians")
        self.rotation.field.setText("1")
        self.search_button = PrimaryButton("Search assemblies")
        self.search_button.clicked.connect(self.search)
        self.decision_note = NoteCard(DECISION_NOTE)
        self.accept_button = GhostButton(ACCEPT_ASSEMBLY)
        self.accept_button.clicked.connect(lambda: self.decide_selected("accept"))
        self.reject_button = DangerButton(REJECT_ASSEMBLY)
        self.reject_button.clicked.connect(lambda: self.decide_selected("reject"))
        self.defer_button = GhostButton(DEFER_ASSEMBLY)
        self.defer_button.clicked.connect(lambda: self.decide_selected("defer"))
        self.reject_join_button = DangerButton(REJECT_CONTAINED_JOIN)
        self.reject_join_button.clicked.connect(self.reject_contained_join)
        self.list_heading = ListHeading("Assembly hypotheses")
        self.hypotheses = HypothesisList()
        self.hypotheses.currentItemChanged.connect(self._on_selected)
        self.detail = MetaLine(ASSEMBLY_REMINDER)
        self.detail.setWordWrap(True)
        self.status = MetaLine("Enter a measured scale, a page-size prior, and N.")
        self.status.setWordWrap(True)

        parameters = Panel("Assembly search")
        for box in (
            self.pixels_per_mm,
            self.uncertainty,
            self.min_width,
            self.max_width,
            self.min_height,
            self.max_height,
            self.n_field,
            self.translation,
            self.rotation,
        ):
            parameters.add(box)
        parameters.add(self.search_button)
        listed = Panel("Assembly hypotheses")
        listed.add(self.list_heading)
        listed.add(self.hypotheses, stretch=1)
        listed.add(self.detail)
        listed.add(self.decision_note)
        listed.add_row(self.accept_button, self.reject_button, self.defer_button)
        listed.add(self.reject_join_button)
        listed.add(self.status)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(SPACE[1], SPACE[1], SPACE[1], SPACE[1])
        layout.setSpacing(SPACE[1])
        layout.addWidget(self.reminder)
        layout.addWidget(self.prior)
        layout.addWidget(parameters)
        layout.addWidget(listed, stretch=1)
        self.setWidget(body)

    def set_search(
        self,
        *,
        pixels_per_mm: float,
        uncertainty: float,
        min_width_mm: float,
        max_width_mm: float,
        min_height_mm: float,
        max_height_mm: float,
        n: int,
        translation_tolerance_mm: float = 1,
        rotation_tolerance_radians: float = 1,
    ) -> None:
        """Fill the search fields. This does not start a search."""
        self.pixels_per_mm.field.setText(str(pixels_per_mm))
        self.uncertainty.field.setText(str(uncertainty))
        self.min_width.field.setText(str(min_width_mm))
        self.max_width.field.setText(str(max_width_mm))
        self.min_height.field.setText(str(min_height_mm))
        self.max_height.field.setText(str(max_height_mm))
        self.n_field.field.setText(str(n))
        self.translation.field.setText(str(translation_tolerance_mm))
        self.rotation.field.setText(str(rotation_tolerance_radians))

    def search(self) -> None:
        """Start one search off the UI thread."""
        if self._busy:
            return
        try:
            params = self._params()
        except (OSError, ValueError, RecursionError) as exc:
            self.status.setText(str(exc))
            self.settled.emit()
            return
        self.last_params = params
        self._busy = True
        self.search_button.setEnabled(False)
        self._set_decisions_enabled(False)
        self.status.setText("Searching assembly hypotheses off the UI thread.")
        if self._executor == "process":
            self._start_process(params)
            return
        self._start_thread(params)

    def shutdown(self) -> None:
        """Wait for the search thread, and stop a worker process if one is up."""
        bridge = self._bridge
        if bridge is not None:
            bridge.shutdown()
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.wait()

    def _params(self) -> dict[str, Any]:
        pool = self._pool()
        request = AssemblyRequest(
            images=pool.images,
            refuse_message=REFUSE_LABEL,
            foreground_threshold=pool.foreground_threshold,
            code_version=pool.code_version,
            pixels_per_mm=_required_float(
                self.pixels_per_mm.field.text(), "pixels_per_mm"
            ),
            uncertainty=_required_float(self.uncertainty.field.text(), "uncertainty"),
            claimed_ppi=None,
            minimum_edge_length_mm=pool.minimum_edge_length_mm,
            enclosed_background_treatment=None,
            border_mount_treatment=pool.border_mount_treatment,
            n=_required_int(self.n_field.field.text()),
            translation_tolerance_mm=_required_float(
                self.translation.field.text(), "translation_tolerance_mm"
            ),
            rotation_tolerance_radians=_required_float(
                self.rotation.field.text(), "rotation_tolerance_radians"
            ),
            min_width_mm=_required_float(self.min_width.field.text(), "min_width_mm"),
            max_width_mm=_required_float(self.max_width.field.text(), "max_width_mm"),
            min_height_mm=_required_float(
                self.min_height.field.text(), "min_height_mm"
            ),
            max_height_mm=_required_float(
                self.max_height.field.text(), "max_height_mm"
            ),
        )
        validate_assembly_request(request)
        return params_from_assembly(request)

    def _start_thread(self, params: dict[str, Any]) -> None:
        thread = _AssembleThread(params)
        thread.finished_job.connect(self._on_thread)
        self._thread = thread
        thread.start()

    def _start_process(self, params: dict[str, Any]) -> None:
        if self._bridge is None:
            bridge = WorkerBridge(self)
            bridge.finished.connect(self._on_process)
            self._bridge = bridge
        self._bridge.start_assemble(params)

    def _on_thread(self, job: object) -> None:
        thread = self._thread
        if thread is not None:
            self.last_thread_id = thread.thread_id
        self._finish(job)

    def _on_process(self, result: object) -> None:
        self._finish(result)

    def validation_log(self) -> ValidationLog | None:
        """The in-memory log for the current search. None before a result."""
        return self._log

    def decide_selected(self, decision: str) -> None:
        """Append accept, reject, or defer on the selected assembly."""
        row = self._selected()
        log = self._log
        if row is None or log is None:
            self.status.setText(SELECT_ASSEMBLY)
            return
        self._decide(log, row.assembly_id, decision)

    def reject_contained_join(self) -> None:
        """Reject the selected assembly's first contained join hypothesis.

        That rejection appends ``contested`` on every assembly in this log
        that lists the join. The join row is not rewritten.
        """
        row = self._selected()
        log = self._log
        if row is None or log is None:
            self.status.setText(SELECT_ASSEMBLY)
            return
        if not row.join_ids:
            self.status.setText(NO_CONTAINED_JOIN)
            return
        self._decide(log, row.join_ids[0], "reject")

    def _finish(self, result: object) -> None:
        self._busy = False
        self.search_button.setEnabled(True)
        self._set_decisions_enabled(True)
        if isinstance(result, AssembleJob) and result.event == "result":
            self._show_rows(result)
        else:
            self._clear(_search_message(result))
        self.settled.emit()

    def _show_rows(self, job: AssembleJob) -> None:
        self._rows = job.rows
        self._page = job.page
        try:
            self._log = _log_for(job)
        except ValueError as exc:
            self._log = None
            self._fill_rows()
            self.list_heading.setText(assembly_list_heading(len(job.rows)))
            self.status.setText(str(exc))
            return
        self._fill_rows()
        count = len(job.rows)
        self.list_heading.setText(assembly_list_heading(count))
        self.status.setText("Ranked assembly hypotheses.")

    def _clear(self, message: str) -> None:
        self._rows = ()
        self._page = None
        self._log = None
        self.hypotheses.clear()
        self.list_heading.setText("Assembly hypotheses")
        self.detail.setText(ASSEMBLY_REMINDER)
        self.status.setText(message)
        self.page_selected.emit(None)

    def _on_selected(self) -> None:
        row = self._selected()
        page = self._page
        if row is None or page is None:
            if not self._rows:
                self.detail.setText(ASSEMBLY_REMINDER)
            self.page_selected.emit(None)
            return
        self.detail.setText(self._detail(row, page))
        self.page_selected.emit(sketch_for(row, page))

    def _decide(self, log: ValidationLog, target_id: uuid.UUID, decision: str) -> None:
        try:
            result = log.decide(
                target_id,
                decision,
                actor=LOCAL_OPERATOR,
                decided_at=_utc_now(),
            )
        except AssemblyAcceptanceBlocked as exc:
            self.status.setText(str(exc))
            return
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self._refresh_lines()
        contested = any(event.status == "contested" for event in result.status_events)
        if contested:
            self.status.setText(CONTAINED_JOIN_REJECTED)
        elif result.decision.decision == "accept":
            self.status.setText(ASSEMBLY_ACCEPTED)
        elif result.decision.decision == "reject":
            self.status.setText(ASSEMBLY_REJECTED)
        else:
            self.status.setText(ASSEMBLY_DEFERRED)

    def _fill_rows(self) -> None:
        self.hypotheses.clear()
        if not self._rows:
            self.hypotheses.addItem(EMPTY_ASSEMBLIES)
            self.detail.setText(ASSEMBLY_REMINDER)
            self.page_selected.emit(None)
            return
        for row in self._rows:
            item = QListWidgetItem(self._line(row))
            item.setData(Qt.ItemDataRole.UserRole, row.rank)
            self.hypotheses.addItem(item)
        self.hypotheses.setCurrentRow(0)

    def _refresh_lines(self) -> None:
        selected = self._selected()
        rank = None if selected is None else selected.rank
        self.hypotheses.blockSignals(True)
        self.hypotheses.clear()
        for row in self._rows:
            item = QListWidgetItem(self._line(row))
            item.setData(Qt.ItemDataRole.UserRole, row.rank)
            self.hypotheses.addItem(item)
        self.hypotheses.blockSignals(False)
        if rank is None:
            self._on_selected()
            return
        for index in range(self.hypotheses.count()):
            item = self.hypotheses.item(index)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == rank:
                self.hypotheses.setCurrentRow(index)
                return
        self._on_selected()

    def _line(self, row: AssemblyRow) -> str:
        return assembly_row_text(
            row,
            status=self._status(row.assembly_id),
            decision=self._decision_word(row.assembly_id),
        )

    def _detail(self, row: AssemblyRow, page: PageBounds) -> str:
        return assembly_detail_text(
            row,
            page,
            status=self._status(row.assembly_id),
            decision=self._decision_word(row.assembly_id),
        )

    def _status(self, target_id: uuid.UUID) -> str | None:
        log = self._log
        if log is None:
            return None
        return log.current_status(target_id)

    def _decision_word(self, target_id: uuid.UUID) -> str | None:
        log = self._log
        if log is None:
            return None
        found: str | None = None
        for item in log.decisions():
            if item.target_hypothesis_id == target_id:
                found = item.decision
        return found

    def _set_decisions_enabled(self, enabled: bool) -> None:
        for button in (
            self.accept_button,
            self.reject_button,
            self.defer_button,
            self.reject_join_button,
        ):
            button.setEnabled(enabled)

    def _selected(self) -> AssemblyRow | None:
        item = self.hypotheses.currentItem()
        if item is None:
            return None
        rank = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(rank, bool) or not isinstance(rank, int):
            return None
        for row in self._rows:
            if row.rank == rank:
                return row
        return None


def _log_for(job: AssembleJob) -> ValidationLog | None:
    if not job.rows:
        return None
    return validation_log_from_records(job.records)


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _search_message(result: object) -> str:
    if isinstance(result, AssembleJob) and result.event == "cancelled":
        return "Assembly search cancelled."
    if isinstance(result, AssembleJob) and result.reason:
        return result.reason
    if isinstance(result, WorkerResult) and result.reason:
        return result.reason
    return "Assembly search failed."


def _field(label: str) -> LabeledField:
    return LabeledField(label)


def _required_float(text: str, label: str) -> float:
    stripped = text.strip()
    if stripped == "":
        raise ValueError(f"{label} is required.")
    try:
        return float(stripped)
    except ValueError as exc:
        raise ValueError(f"{label} is a number.") from exc


def _required_int(text: str) -> int:
    stripped = text.strip()
    if stripped == "":
        raise ValueError("N is an integer greater than or equal to 1.")
    try:
        return int(stripped)
    except ValueError as exc:
        raise ValueError("N is an integer greater than or equal to 1.") from exc
