"""Read-only assemblies dock.

The dock asks for a measured scale, a page-size prior, and N, then runs
the same ``assemble`` job as the worker. The list is the physical order.
Every row is a hypothesis. Rank 1 is not the page. Accept, reject, and
defer are not in this dock.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QDockWidget, QListWidgetItem, QVBoxLayout, QWidget

from prw.assembly_run import AssemblyRequest
from prw.assembly_view import (
    ASSEMBLY_REMINDER,
    EMPTY_ASSEMBLIES,
    PAGE_PRIOR,
    AssemblyPool,
    AssemblyRow,
    PageBounds,
    assembly_list_heading,
    detail_text,
    sketch_for,
)
from prw.ui.components import (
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

    def _finish(self, result: object) -> None:
        self._busy = False
        self.search_button.setEnabled(True)
        if isinstance(result, AssembleJob) and result.event == "result":
            self._show_rows(result)
        else:
            self._clear(_search_message(result))
        self.settled.emit()

    def _show_rows(self, job: AssembleJob) -> None:
        self._rows = job.rows
        self._page = job.page
        self.hypotheses.clear()
        if not job.rows:
            self.hypotheses.addItem(EMPTY_ASSEMBLIES)
            self.detail.setText(ASSEMBLY_REMINDER)
            self.page_selected.emit(None)
        else:
            for row in job.rows:
                item = QListWidgetItem(row.line())
                item.setData(Qt.ItemDataRole.UserRole, row.rank)
                self.hypotheses.addItem(item)
            self.hypotheses.setCurrentRow(0)
        count = len(job.rows)
        self.list_heading.setText(assembly_list_heading(count))
        self.status.setText("Ranked assembly hypotheses.")

    def _clear(self, message: str) -> None:
        self._rows = ()
        self._page = None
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
        self.detail.setText(detail_text(row, page))
        self.page_selected.emit(sketch_for(row, page))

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
