"""Assemblies dock.

The dock asks for a measured scale, a page-size prior, and N, then runs
the same ``assemble`` job as the worker. The list is the physical order.
Every row is a hypothesis. Rank 1 is not the page.

Accept, reject, and defer append a validation decision on the selected
assembly. Accept is refused when a contained join is rejected. Rejecting
a contained join appends ``contested`` on every assembly that lists it.
The hypothesis row is not rewritten.

Edit placements is off until the operator checks it. A move then writes
a new human assembly hypothesis. The earlier assembly stays.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDockWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from prw.assemblies import (
    AssemblyLog,
    commit_placement_revision,
    revise_placement,
)
from prw.assembly_run import AssemblyRequest
from prw.assembly_view import (
    ACCEPT_ASSEMBLY,
    ASSEMBLY_ACCEPTED,
    ASSEMBLY_DEFERRED,
    ASSEMBLY_REJECTED,
    ASSEMBLY_REMINDER,
    CONTAINED_JOIN_REJECTED,
    DEFER_ASSEMBLY,
    EDIT_NOTE,
    EDIT_PLACEMENTS,
    EMPTY_ASSEMBLIES,
    NO_CONTAINED_JOIN,
    PAGE_PRIOR,
    PLACEMENT_REVISED,
    REJECT_ASSEMBLY,
    REJECT_CONTAINED_JOIN,
    SELECT_ASSEMBLY,
    AssemblyPool,
    AssemblyRow,
    PageBounds,
    PagePlacement,
    assembly_detail_text,
    assembly_list_heading,
    assembly_row_text,
    sketch_for,
    translate_placement,
)
from prw.joins import RigidTransform
from prw.provenance import AssemblyContent, StatusStream
from prw.review import DECISION_NOTE, LOCAL_OPERATOR
from prw.schema import StoreError
from prw.store import ProjectStore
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

    edit_mode_changed = Signal(bool)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        executor: str,
        pool: Callable[[], AssemblyPool],
        session_id: str,
    ) -> None:
        super().__init__("Assemblies", parent)
        if executor not in {"thread", "process"}:
            raise ValueError("executor is thread or process.")
        if not isinstance(session_id, str) or session_id.strip() == "":
            raise ValueError("session_id is required.")
        self.setObjectName("assembliesDock")
        self._executor = executor
        self._pool = pool
        self._session_id = session_id
        self._busy = False
        self._rows: tuple[AssemblyRow, ...] = ()
        self._page: PageBounds | None = None
        self._log: ValidationLog | None = None
        self._thread: _AssembleThread | None = None
        self._bridge: WorkerBridge | None = None
        self._project: ProjectStore | None = None
        self._contents: dict[uuid.UUID, AssemblyContent] = {}
        self._poses: dict[uuid.UUID, RigidTransform] = {}
        self._shown: dict[uuid.UUID, tuple[PagePlacement, ...]] = {}
        self._heads: dict[uuid.UUID, AssemblyContent] = {}
        self._revision_log = AssemblyLog()
        self._revision_stream = StatusStream()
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
        self.edit_placements = QCheckBox(EDIT_PLACEMENTS)
        self.edit_placements.setObjectName("editPlacements")
        self.edit_placements.setChecked(False)
        self.edit_placements.toggled.connect(self._on_edit_toggled)
        self.edit_note = NoteCard(EDIT_NOTE)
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
        parameters.add(self.edit_placements)
        parameters.add(self.edit_note)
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

    def set_project(self, store: ProjectStore | None) -> None:
        """Remember the open project. ``None`` keeps revisions in memory."""
        if store is not None and not isinstance(store, ProjectStore):
            raise TypeError("A placement revision is written into a ProjectStore.")
        self._project = store

    def placement_revisions(self) -> tuple[AssemblyContent, ...]:
        """Human assembly revisions written from this dock, oldest first."""
        return self._revision_log.rows

    def move_placement(
        self, fragment_id: object, delta_x: float, delta_y: float
    ) -> None:
        """Append one human revision for the selected assembly.

        The ranked row is not rewritten. A project, when open, receives
        the new row beside the earlier one.
        """
        if not isinstance(fragment_id, uuid.UUID):
            self.status.setText("A placement revision moves one placed fragment.")
            return
        row = self._selected()
        page = self._page
        if row is None or page is None:
            self.status.setText(SELECT_ASSEMBLY)
            return
        earlier = self._heads.get(row.assembly_id, self._contents.get(row.assembly_id))
        if earlier is None:
            self.status.setText("A placement revision cites an assembly.")
            return
        try:
            pose, revision = revise_placement(
                earlier,
                self._poses,
                fragment_id=fragment_id,
                delta_x=delta_x,
                delta_y=delta_y,
                operator_id=LOCAL_OPERATOR,
                session_id=self._session_id,
            )
        except (TypeError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        recorded_at = _utc_now()
        if self._project is not None:
            cited = tuple(
                self._poses[item.transform_id]
                for item in earlier.placements
                if item.transform_id in self._poses
            )
            try:
                commit_placement_revision(
                    self._project,
                    earlier=earlier,
                    revision=revision,
                    pose=pose,
                    recorded_at=recorded_at,
                    actor=LOCAL_OPERATOR,
                    poses=cited,
                )
            except (StoreError, ValueError) as exc:
                self.status.setText(str(exc))
                return
        self._revision_log.insert(
            self._revision_stream,
            revision,
            recorded_at=recorded_at,
            actor=LOCAL_OPERATOR,
        )
        self._heads[row.assembly_id] = revision
        self._poses[pose.id] = pose
        shown = self._shown.get(row.assembly_id, row.placements)
        self._shown[row.assembly_id] = tuple(
            translate_placement(item, delta_x, delta_y)
            if item.fragment_id == fragment_id
            else item
            for item in shown
        )
        self._refresh_selection()
        self.status.setText(PLACEMENT_REVISED)

    def _on_edit_toggled(self, enabled: bool) -> None:
        self.edit_mode_changed.emit(enabled)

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
        self._remember(job)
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
        self._refresh_selection()

    def _refresh_selection(self) -> None:
        row = self._selected()
        page = self._page
        if row is None or page is None:
            return
        text = self._detail(row, page)
        if row.assembly_id in self._heads:
            text = f"{text} {PLACEMENT_REVISED}"
        self.detail.setText(text)
        self._emit_sketch(row, page)

    def _remember(self, job: AssembleJob) -> None:
        for item in job.records:
            if isinstance(item, AssemblyContent):
                self._contents[item.id] = item
            elif isinstance(item, RigidTransform):
                self._poses[item.id] = item

    def _emit_sketch(self, row: AssemblyRow, page: PageBounds) -> None:
        shown = self._shown.get(row.assembly_id)
        if shown is None:
            self.page_selected.emit(sketch_for(row, page))
            return
        self.page_selected.emit(
            sketch_for(
                AssemblyRow(
                    rank=row.rank,
                    assembly_id=row.assembly_id,
                    score=row.score,
                    epistemic_class=row.epistemic_class,
                    channel=row.channel,
                    hypothesis_type=row.hypothesis_type,
                    producer=row.producer,
                    join_ids=row.join_ids,
                    unplaced_labels=row.unplaced_labels,
                    placements=shown,
                ),
                page,
            )
        )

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

    def selected_head_id(self) -> uuid.UUID | None:
        """The head of the selected assembly revision, or None."""
        row = self._selected()
        if row is None:
            return None
        head = self._heads.get(row.assembly_id)
        if head is None:
            return row.assembly_id
        return head.id

    def show_cited_assembly(self, assembly_id: uuid.UUID) -> bool:
        """Select the ranked row that cites ``assembly_id``.

        The assembly list is not cleared. ``False`` means that id is not in
        the current list.
        """
        if not isinstance(assembly_id, uuid.UUID):
            raise TypeError("assembly_id is a UUID.")
        for index, row in enumerate(self._rows):
            head = self._heads.get(row.assembly_id)
            cited = row.assembly_id if head is None else head.id
            if assembly_id in {row.assembly_id, cited}:
                self.hypotheses.setCurrentRow(index)
                return True
        return False

    def status_of(self, assembly_id: uuid.UUID) -> str | None:
        """Current status of ``assembly_id``, when this dock has one."""
        if not isinstance(assembly_id, uuid.UUID):
            raise TypeError("assembly_id is a UUID.")
        revised = self._revision_stream.current_status(assembly_id)
        if revised is not None:
            return revised
        return self._status(assembly_id)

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
