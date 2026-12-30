"""Napari-style dock workbench for ranked join hypotheses.

The window is a dock layout around one central pixel canvas, not a single
review dialog: a fragment library and rank parameters dock on the left, a
ranked-join list and an inspector dock on the right, and docks show and
hide from the View menu so later assembly and export docks can plug in
without crowding the canvas. The canvas draws the real decoded TIFF pixels
of every pool fragment; outlines, the selected join hypothesis, and later
assemblies are overlay layers whose visibility, opacity, and contrast the
inspector controls. Pan, zoom, and home are first-class, and the painted
scale bar names the rank frame's unit (``mm`` with a measured scale,
``px`` when calibration is absent).

The shell calls only headless use cases through ``prw.workbench``: one load
runs on a ``QThread`` and never enters ``load_ranked_joins`` on the UI
thread, mirroring ADR-0005 and ADR-0015. ``--executor process`` runs that
rank in ``python -m prw.worker`` instead. The default is ``thread``, and
``_LoadThread`` stays the default path. The window never scores a join;
every row stays a hypothesis and rank 1 is never a mate. The status bar
shows one label, ``local-operator`` and this window's session id. There is
no role field. Scholar, imaging operator, and benchmark operator are jobs,
not stored roles. Closing the window waits for the running load.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import threading
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QAction, QCloseEvent, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QLabel,
    QListWidgetItem,
    QMainWindow,
    QVBoxLayout,
    QWidget,
)

from prw import __version__
from prw.assembly_view import (
    ASSEMBLY_REMINDER,
    PAGE_PRIOR,
    AssemblyPool,
    PageFrameSketch,
)
from prw.join_rank import HUMAN_REVIEW_COUNT, require_review_count
from prw.rank_project import write_review_session
from prw.review import (
    DECISION_NOTE,
    EMPTY_JOINS,
    LOCAL_OPERATOR,
    REVIEW_BANNER,
    DecisionWord,
    PoolImage,
    RankRequest,
    ReviewFailure,
    ReviewSession,
    failure_line,
    review_list_heading,
    row_line,
)
from prw.schema import StoreError
from prw.segment import FRAME_MODE_SUPPORT, NOT_ABOVE_FRAME_SPLIT
from prw.store import ProjectStore, SyncNotice, init_project, open_project
from prw.syncroot import current_platform
from prw.synthetic_tear import generate_synthetic_leaf
from prw.ui.components import (
    BannerCard,
    DangerButton,
    Field,
    FragmentCanvas,
    GhostButton,
    HypothesisList,
    LabeledField,
    LayerControls,
    ListHeading,
    MetaLine,
    NoteCard,
    Panel,
    PoolList,
    PrimaryButton,
)
from prw.ui.docks.assemblies import AssembliesDock
from prw.ui.docks.readings import ReadingsDock
from prw.ui.docks.reconstructions import ReconstructionsDock
from prw.ui.export_dialog import ExportDialog
from prw.ui.qt_exit import install_hard_exit
from prw.ui.theme import apply_theme, current_mode, modes
from prw.ui.tokens import DEFAULT_MODE, SPACE
from prw.ui.worker_bridge import WorkerBridge
from prw.workbench import WorkbenchLoad, assemble_workbench_load, load_workbench_pool
from prw.worker_client import WorkerResult

install_hard_exit()

HYPOTHESIS_REMINDER = "Every join is a hypothesis. Rank 1 is not a mate."


class _LoadThread(QThread):
    """One pool load. The UI thread does not enter ``load_workbench_pool``."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, request: RankRequest) -> None:
        super().__init__()
        self._request = request
        self.thread_id = 0

    def run(self) -> None:
        self.thread_id = threading.get_ident()
        try:
            outcome = load_workbench_pool(self._request)
        except (OSError, ValueError, RecursionError) as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(outcome)


class _DecodeThread(QThread):
    """Decode pixels for a rank the worker process already finished."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(
        self, request: RankRequest, outcome: ReviewSession | ReviewFailure
    ) -> None:
        super().__init__()
        self._request = request
        self._outcome = outcome
        self.thread_id = 0

    def run(self) -> None:
        self.thread_id = threading.get_ident()
        try:
            load = assemble_workbench_load(self._request, self._outcome)
        except (OSError, ValueError, RecursionError) as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(load)


class WorkbenchWindow(QMainWindow):
    """Dock-layout workbench: pixel canvas, fragment library, joins, inspector."""

    settled = Signal()

    def __init__(
        self, theme_mode: str = DEFAULT_MODE, *, executor: str = "thread"
    ) -> None:
        super().__init__()
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, theme_mode)
        self.setWindowTitle("Parchment Reconstruction Workbench — hypotheses")
        self.last_load_thread_id = 0
        self._images: list[PoolImage] = []
        self._load: WorkbenchLoad | None = None
        self._session: ReviewSession | None = None
        if executor not in {"thread", "process"}:
            raise ValueError("executor is thread or process.")
        self._executor = executor
        self._thread: _LoadThread | _DecodeThread | None = None
        self._bridge: WorkerBridge | None = None
        self._pending_request: RankRequest | None = None
        self._demo: tempfile.TemporaryDirectory[str] | None = None
        self._review_count = HUMAN_REVIEW_COUNT
        self._project: ProjectStore | None = None
        self._ranked_sources: tuple[Path, ...] = ()
        self._export_dialog: ExportDialog | None = None

        self.banner = BannerCard(REVIEW_BANNER)
        self.canvas = FragmentCanvas()
        self.canvas.view_changed.connect(self._update_view_label)

        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(SPACE[2], SPACE[2], SPACE[2], SPACE[2])
        center_layout.setSpacing(SPACE[1])
        center_layout.addWidget(self.banner)
        center_layout.addWidget(self.canvas, stretch=1)
        self.setCentralWidget(center)

        self.frame_label = QLabel("frame — · unit —")
        self.status_label = QLabel("Add images, then rank joins.")
        self.hypothesis_label = QLabel(HYPOTHESIS_REMINDER)
        self.session_id = str(uuid.uuid4())
        self.operator_label = QLabel(f"{LOCAL_OPERATOR} · {self.session_id}")
        self.operator_label.setObjectName("operatorSession")
        bar = self.statusBar()
        bar.addWidget(self.frame_label)
        bar.addWidget(self.status_label, stretch=1)
        self.project_label = QLabel("")
        self.project_label.setObjectName("projectNotice")
        self.project_label.setVisible(False)
        bar.addPermanentWidget(self.project_label)
        bar.addPermanentWidget(self.hypothesis_label)
        bar.addPermanentWidget(self.operator_label)

        self._build_fragments_dock()
        self._build_joins_dock()
        self._build_inspector_dock()
        self._register_assemblies_dock()
        self._register_reconstructions_dock()
        self._register_readings_dock()
        self._hide_assemblies_on_first_show = True
        self._hide_reconstructions_on_first_show = True
        self._hide_readings_on_first_show = True
        self._build_file_menu()
        self._build_view_menu()
        self.resize(1440, 900)

    # ---- dock construction ----

    def _build_fragments_dock(self) -> None:
        self.label_field = Field("fragment label")
        self._parameter_fields: list[LabeledField] = []
        self.threshold = self._field("Foreground threshold", "1")
        self.border_mount = self._field(
            "Border mount treatment (empty: omitted)",
            "",
            "not_above_frame_split or frame_mode_support",
        )
        self.pixels_per_mm = self._field(
            "Pixels per millimetre (empty: pixel space)",
            "",
            "absent: rank in source pixels",
        )
        self.uncertainty = self._field(
            "Scale uncertainty (empty: pixel space)", "", "absent with the scale"
        )
        self.minimum_edge = self._field(
            "Minimum edge length, millimetres (only with a measured scale)", "0"
        )
        self.code_version = self._field("Code version", __version__)

        add_image = GhostButton("Add image")
        add_image.clicked.connect(self._add_image)
        remove_image = GhostButton("Remove image")
        remove_image.clicked.connect(self._remove_image)
        self.rank_button = PrimaryButton("Rank joins")
        self.rank_button.clicked.connect(self.rank)
        synthetic = GhostButton("Load synthetic pair")
        synthetic.clicked.connect(self.load_synthetic_pair)

        self.pool = PoolList()
        pool_panel = Panel("Fragment pool")
        pool_panel.add(self.label_field)
        pool_panel.add_row(add_image, remove_image)
        pool_panel.add(self.pool, stretch=1)

        parameters = Panel("Rank parameters")
        for box in self._parameter_fields:
            parameters.add(box)
        parameters.add(self.rank_button)
        parameters.add(synthetic)

        dock = QDockWidget("Fragments", self)
        dock.setObjectName("fragmentsDock")
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(SPACE[1], SPACE[1], SPACE[1], SPACE[1])
        layout.setSpacing(SPACE[1])
        layout.addWidget(pool_panel, stretch=1)
        layout.addWidget(parameters)
        dock.setWidget(body)
        self.fragments_dock = dock
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)

    def _build_joins_dock(self) -> None:
        self.list_heading = ListHeading("Ranked join hypotheses")
        self.hypotheses = HypothesisList()
        self.hypotheses.currentItemChanged.connect(self._selection_changed)
        self.decision_note = NoteCard(DECISION_NOTE)
        reject = DangerButton("Reject hypothesis")
        reject.clicked.connect(lambda: self._decide("reject"))
        keep = GhostButton("Keep as hypothesis")
        keep.clicked.connect(lambda: self._decide("accept"))
        defer = GhostButton("Defer")
        defer.clicked.connect(lambda: self._decide("defer"))

        panel = Panel("Hypotheses")
        panel.add(self.list_heading)
        panel.add(self.hypotheses, stretch=1)
        panel.add(self.decision_note)
        panel.add_row(reject, keep, defer)

        dock = QDockWidget("Ranked joins", self)
        dock.setObjectName("joinsDock")
        dock.setWidget(panel)
        self.joins_dock = dock
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)

    def _build_inspector_dock(self) -> None:
        self.layer_controls: dict[str, LayerControls] = {}
        layers_panel = Panel("Layers")
        captions = {
            "fragments": "Decoded TIFF pixels of every pool fragment.",
            "outlines": (
                "Machine interpretation outlines in the rank frame. "
                "Epistemic class interpretation, producer machine."
            ),
            "joins": (
                "The selected hypothesis: the moved fragment posed onto the "
                "anchor. Epistemic class hypothesis."
            ),
            "assemblies": "No assemblies in this session. Assembly docks plug in here.",
        }
        for name in self.canvas.layers():
            controls = LayerControls(name, captions[name])
            controls.visibility_changed.connect(
                lambda visible, n=name: self.canvas.set_layer_visible(n, visible)
            )
            controls.opacity_changed.connect(
                lambda value, n=name: self.canvas.set_layer_opacity(n, value)
            )
            controls.contrast_changed.connect(
                lambda value, n=name: self.canvas.set_layer_contrast(n, value)
            )
            self.layer_controls[name] = controls
            layers_panel.add(controls)
        self.assemblies_note = MetaLine(captions["assemblies"])
        layers_panel.add(self.assemblies_note)

        self.legend = MetaLine("Select a hypothesis to pose it on the canvas.")
        self.selection_detail = MetaLine("")
        self.caption = MetaLine("")
        selection_panel = Panel("Selection")
        selection_panel.add(self.selection_detail)
        selection_panel.add(self.legend)
        selection_panel.add(self.caption)

        self.zoom_label = MetaLine("zoom 100%")
        home = GhostButton("Home view")
        home.clicked.connect(self.canvas.home_view)
        view_panel = Panel("View")
        view_panel.add(self.zoom_label)
        view_panel.add_row(home)

        dock = QDockWidget("Inspector", self)
        dock.setObjectName("inspectorDock")
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(SPACE[1], SPACE[1], SPACE[1], SPACE[1])
        layout.setSpacing(SPACE[1])
        layout.addWidget(layers_panel)
        layout.addWidget(selection_panel)
        layout.addWidget(view_panel)
        dock.setWidget(body)
        self.inspector_dock = dock
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)

    def _register_assemblies_dock(self) -> None:
        """Register the assemblies dock. It stays hidden until the View menu."""
        dock = AssembliesDock(
            self,
            executor=self._executor,
            pool=self._assembly_pool,
            session_id=self.session_id,
        )
        self.assemblies_dock = dock
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.setVisible(False)
        dock.page_selected.connect(self._show_assembly_page)
        dock.edit_mode_changed.connect(self.canvas.set_edit_placements)
        self.canvas.placement_moved.connect(dock.move_placement)

    def _register_reconstructions_dock(self) -> None:
        """Register the working-reconstructions dock. It stays hidden."""
        dock = ReconstructionsDock(
            self,
            session_id=self.session_id,
            assembly_head=self.assemblies_dock.selected_head_id,
            show_assembly=self.assemblies_dock.show_cited_assembly,
            assembly_status=self.assemblies_dock.status_of,
        )
        self.reconstructions_dock = dock
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.setVisible(False)

    def _register_readings_dock(self) -> None:
        """Register the readings dock. It stays hidden until the View menu."""
        dock = ReadingsDock(self, session_id=self.session_id, executor=self._executor)
        dock.bind_canvas(
            self.canvas,
            code_version=lambda: self.code_version.text().strip() or __version__,
        )
        self.readings_dock = dock
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.setVisible(False)

    def _assembly_pool(self) -> AssemblyPool:
        if not self._images:
            raise ValueError("A pool image is one label and one existing path.")
        return AssemblyPool(
            images=tuple((image.path, image.label) for image in self._images),
            foreground_threshold=_int_field(
                self.threshold.text(), "foreground_threshold"
            ),
            code_version=self.code_version.text(),
            minimum_edge_length_mm=_float_field(
                self.minimum_edge.text(), "minimum_edge_length_mm"
            ),
            border_mount_treatment=_optional_mount_field(self.border_mount.text()),
        )

    def _show_assembly_page(self, sketch: object) -> None:
        if isinstance(sketch, PageFrameSketch):
            self.canvas.show_page_frame(sketch)
            self.assemblies_note.setText(
                f"{ASSEMBLY_REMINDER} frame page_global_mm. {PAGE_PRIOR}."
            )
            return
        self.canvas.show_page_frame(None)
        self.assemblies_note.setText(
            "No assemblies in this session. Assembly docks plug in here."
        )

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._hide_assemblies_on_first_show:
            self._hide_assemblies_on_first_show = False
            self.assemblies_dock.setVisible(False)
        if self._hide_reconstructions_on_first_show:
            self._hide_reconstructions_on_first_show = False
            self.reconstructions_dock.setVisible(False)
        if self._hide_readings_on_first_show:
            self._hide_readings_on_first_show = False
            self.readings_dock.setVisible(False)

    def _build_file_menu(self) -> None:
        """Open or create a project. The default launch has none.

        The menu items do not change the docks, Rank joins, or the decision
        buttons. A project notice stays hidden until a project is open.
        """
        menu = self.menuBar().addMenu("&File")
        menu.setObjectName("fileMenu")
        new_project = QAction("New project", self)
        new_project.setObjectName("newProjectAction")
        new_project.triggered.connect(self._new_project)
        open_project_action = QAction("Open project", self)
        open_project_action.setObjectName("openProjectAction")
        open_project_action.triggered.connect(self._open_project)
        menu.addAction(new_project)
        menu.addAction(open_project_action)

    def _new_project(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "New project")
        if selected == "":
            return
        self.open_project_at(Path(selected), create=True)

    def _open_project(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "Open project")
        if selected == "":
            return
        self.open_project_at(Path(selected), create=False)

    def open_project_at(self, path: Path, *, create: bool) -> None:
        """Create or open ``path``. A sync-root match warns and does not refuse."""
        home = Path.home()
        platform = current_platform()
        try:
            store = (
                init_project(path, home=home, env=os.environ, platform=platform)
                if create
                else open_project(path, home=home, env=os.environ, platform=platform)
            )
        except StoreError as exc:
            self._show_project_notice(exc.notices)
            self.status_label.setText(str(exc))
            return
        if self._project is not None:
            self._project.close()
        self._project = store
        self.assemblies_dock.set_project(store)
        self.reconstructions_dock.set_project(store)
        self.readings_dock.set_project(store)
        dialog = self._export_dialog
        if dialog is not None:
            dialog.set_project(store)
        self._show_project_notice(store.notices)

    def _show_project_notice(self, notices: tuple[object, ...]) -> None:
        messages = [item.message for item in notices if isinstance(item, SyncNotice)]
        if not messages:
            self.project_label.clear()
            self.project_label.setVisible(False)
            return
        self.project_label.setText(" ".join(messages))
        self.project_label.setVisible(True)

    def _persist_session(self, session: ReviewSession) -> bool:
        """Write the session when a project is open. No project is success."""
        project = self._project
        if project is None:
            return True
        try:
            write_review_session(project, session, self._ranked_sources)
        except StoreError as exc:
            self.status_label.setText(str(exc))
            return False
        return True

    def _build_view_menu(self) -> None:
        menu = self.menuBar().addMenu("&View")
        for dock in (
            self.fragments_dock,
            self.joins_dock,
            self.inspector_dock,
            self.assemblies_dock,
            self.reconstructions_dock,
            self.readings_dock,
        ):
            menu.addAction(dock.toggleViewAction())
        menu.addSeparator()
        export_action = QAction("Export", self)
        export_action.setObjectName("exportAction")
        export_action.triggered.connect(self.open_export_dialog)
        menu.addAction(export_action)
        menu.addSeparator()
        home = QAction("Home view", self)
        home.triggered.connect(self.canvas.home_view)
        menu.addAction(home)
        menu.addSeparator()
        for mode in modes():
            action = QAction(f"Theme: {mode}", self)
            action.setCheckable(True)
            action.setChecked(mode == current_mode())
            action.triggered.connect(
                lambda checked=False, m=mode: self._switch_theme(m)
            )
            menu.addAction(action)

    def open_export_dialog(self) -> None:
        """Show the Export dialog. The default launch does not open it."""
        dialog = self._export_dialog
        if dialog is None:
            dialog = ExportDialog(self, executor=self._executor)
            self._export_dialog = dialog
        dialog.set_project(self._project)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def export_dialog_visible(self) -> bool:
        """True when the Export dialog is open. False on the default launch."""
        dialog = self._export_dialog
        return dialog is not None and dialog.isVisible()

    def _switch_theme(self, mode: str) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, mode)
        self.canvas.update()

    # ---- pool and parameters (same contract as the review window) ----

    def _field(self, label: str, text: str, placeholder: str = "") -> Field:
        """Register a labeled parameter field and return its inner input."""
        box = LabeledField(label, placeholder)
        box.field.setText(text)
        self._parameter_fields.append(box)
        return box.field

    def set_parameters(
        self,
        *,
        foreground_threshold: int,
        pixels_per_mm: float | None,
        uncertainty: float | None,
        minimum_edge_length_mm: float,
        code_version: str,
        review_count: int = HUMAN_REVIEW_COUNT,
        border_mount_treatment: str | None = None,
    ) -> None:
        self.threshold.setText(str(foreground_threshold))
        self.border_mount.setText(
            "" if border_mount_treatment is None else border_mount_treatment
        )
        self.pixels_per_mm.setText("" if pixels_per_mm is None else str(pixels_per_mm))
        self.uncertainty.setText("" if uncertainty is None else str(uncertainty))
        self.minimum_edge.setText(str(minimum_edge_length_mm))
        self.code_version.setText(code_version)
        self._review_count = require_review_count(review_count)

    def add_pool_image(self, label: str, path: Path) -> None:
        self._images.append(PoolImage(label=label, path=path))
        self._refresh_pool()

    def rank(self) -> None:
        """Start one pool load on a worker thread."""
        if self._thread is not None and self._thread.isRunning():
            return
        if self._bridge is not None and self._bridge.is_running():
            return
        try:
            request = self._request()
        except ValueError as exc:
            self.status_label.setText(str(exc))
            self.settled.emit()
            return
        self._ranked_sources = tuple(image.path for image in request.images)
        self._set_busy(True)
        self.status_label.setText("Loading the pool off the UI thread.")
        if self._executor == "process":
            self._start_process(request)
            return
        thread = _LoadThread(request)
        thread.succeeded.connect(self._on_loaded)
        thread.failed.connect(self._on_load_failed)
        thread.finished.connect(self._on_load_finished)
        self._thread = thread
        thread.start()

    def load_synthetic_pair(self) -> None:
        """Write a disposable synthetic leaf and rank two of its pieces."""
        if self._thread is not None and self._thread.isRunning():
            return
        if self._bridge is not None and self._bridge.is_running():
            return
        if self._demo is not None:
            self._demo.cleanup()
        self._demo = tempfile.TemporaryDirectory(prefix="prw-workbench-")
        root = Path(self._demo.name)
        code = self.code_version.text().strip() or __version__
        generate_synthetic_leaf(
            root / "benchmarks",
            images_dir=root / "images",
            missing_fragment_percentage=0,
            edge_erosion=0,
            rotation=0,
            lighting_variation=0,
            random_seed=3,
            code_version=code,
        )
        fragments = sorted((root / "images").glob("fragment-*.tif"))
        if len(fragments) < 2:
            self.status_label.setText(
                "The synthetic leaf did not write two fragment images."
            )
            self.settled.emit()
            return
        second = fragments[2] if len(fragments) >= 3 else fragments[1]
        self._images = [
            PoolImage(label="piece-a", path=fragments[0]),
            PoolImage(label="piece-b", path=second),
        ]
        self._refresh_pool()
        self.rank()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.assemblies_dock.shutdown()
        self.readings_dock.shutdown()
        dialog = self._export_dialog
        if dialog is not None:
            dialog.shutdown()
        bridge = self._bridge
        if bridge is not None:
            bridge.shutdown()
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.wait()
        if self._demo is not None:
            self._demo.cleanup()
            self._demo = None
        if self._project is not None:
            self._project.close()
            self._project = None
            if dialog is not None:
                dialog.set_project(None)
        event.accept()

    # ---- load callbacks ----

    def _request(self) -> RankRequest:
        if not self._images:
            raise ValueError("A pool image is one label and one existing path.")
        return RankRequest(
            images=tuple(self._images),
            foreground_threshold=_int_field(
                self.threshold.text(), "foreground_threshold"
            ),
            border_mount_treatment=_optional_mount_field(self.border_mount.text()),
            pixels_per_mm=_optional_float_field(
                self.pixels_per_mm.text(), "pixels_per_mm"
            ),
            uncertainty=_optional_float_field(self.uncertainty.text(), "uncertainty"),
            minimum_edge_length_mm=_float_field(
                self.minimum_edge.text(), "minimum_edge_length_mm"
            ),
            code_version=self.code_version.text().strip(),
            recorded_at=_utc_now(),
        )

    def _on_loaded(self, load: object) -> None:
        self._remember_thread()
        if not isinstance(load, WorkbenchLoad):
            raise TypeError("The load thread returned an unknown record.")
        self._load = load
        self.canvas.set_pool(load)
        if isinstance(load.outcome, ReviewSession):
            self._show_session(load.outcome)
        else:
            self._show_failure(load.outcome)
        self._update_frame_label()
        self._update_view_label()
        self.settled.emit()

    def _on_load_failed(self, message: str) -> None:
        self._remember_thread()
        self._load = None
        self._session = None
        self.canvas.set_pool(None)
        self.banner.setText(REVIEW_BANNER)
        self.decision_note.setText(DECISION_NOTE)
        self.list_heading.setText("Ranked join hypotheses")
        self.status_label.setText(message)
        self._fill((message,), ())
        self._on_selected()
        self._update_frame_label()
        self.settled.emit()

    def _start_process(self, request: RankRequest) -> None:
        self._pending_request = request
        bridge = WorkerBridge(self)
        bridge.finished.connect(self._on_process_finished)
        self._bridge = bridge
        bridge.start(request)

    def _on_process_finished(self, result: object) -> None:
        if not isinstance(result, WorkerResult):
            raise TypeError("The worker bridge returned an unknown record.")
        pending = self._pending_request
        if result.session is not None and pending is not None:
            thread = _DecodeThread(pending, result.session)
            thread.succeeded.connect(self._on_loaded)
            thread.failed.connect(self._on_load_failed)
            thread.finished.connect(self._on_load_finished)
            self._thread = thread
            thread.start()
            return
        if result.failure is not None:
            self._show_failure(result.failure)
        elif result.event == "cancelled":
            self.status_label.setText(
                "Rank cancelled. Partial rows were kept. Every join is a hypothesis."
            )
        else:
            reason = result.reason or "worker_terminated"
            self.status_label.setText(f"Rank failed: {reason}.")
        self._set_busy(False)
        self.settled.emit()

    def _on_load_finished(self) -> None:
        if self.status_label.text() == "Loading the pool off the UI thread.":
            self.status_label.setText("Load stopped before a result.")
            self.settled.emit()
        self._set_busy(False)

    # ---- session display ----

    def _show_session(self, session: ReviewSession) -> None:
        self._session = session
        self.banner.setText(session.banner())
        self.decision_note.setText(session.decision_note())
        self._show_ranked_list(session)
        if self._persist_session(session):
            self.status_label.setText("Ranked hypotheses.")
        rows = session.rows()
        if rows:
            self._select(str(rows[0].join_id))
        else:
            self._on_selected()

    def _show_failure(self, failure: ReviewFailure) -> None:
        self._session = None
        self.banner.setText(REVIEW_BANNER)
        self.decision_note.setText(DECISION_NOTE)
        self.list_heading.setText("Ranked join hypotheses")
        line = failure_line(failure)
        self.status_label.setText(line)
        self._fill((line,), ())
        self._on_selected()

    def _decide(self, decision: DecisionWord) -> None:
        session = self._session
        join_id = self._selected_id()
        if session is None or join_id is None:
            self.status_label.setText("Select a hypothesis.")
            return
        session.decide(
            join_id,
            decision,
            actor=LOCAL_OPERATOR,
            decided_at=_utc_now(),
        )
        self._show_ranked_list(session)
        self._select(str(join_id))
        if self._persist_session(session):
            self.status_label.setText(
                "Recorded a validation decision. The other hypotheses stay."
            )

    def _show_ranked_list(self, session: ReviewSession) -> None:
        """List the same top-N prefix ``prw rank`` prints."""
        rows = session.rows()
        shown = rows[: require_review_count(self._review_count)]
        self.list_heading.setText(review_list_heading(len(shown), len(rows)))
        if not shown:
            self._fill((EMPTY_JOINS,), ())
            return
        self._fill(
            tuple(row_line(row) for row in shown),
            tuple(row.join_id for row in shown),
        )

    def _on_selected(self) -> None:
        session = self._session
        join_id = self._selected_id()
        if session is None or join_id is None:
            self.legend.setText("Select a hypothesis to pose it on the canvas.")
            self.selection_detail.setText("")
            self.caption.setText("")
            self.canvas.select_join(None)
            return
        sketch = session.placement(join_id)
        self.canvas.select_join(join_id)
        row = session.row(join_id)
        decision = "" if row.decision is None else f" · validation {row.decision}"
        self.selection_detail.setText(
            f"Rank {row.rank} · {row.fragment_a_label} + {row.fragment_b_label} · "
            f"physical score {row.score} · status {row.status}{decision}"
        )
        self.legend.setText(
            f"{sketch.moved_label} moved by the stored pose onto "
            f"{sketch.anchor_label}. Epistemic class {sketch.epistemic_class}."
        )
        self.caption.setText(sketch.caption)

    def _selection_changed(
        self,
        _current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        self._on_selected()

    # ---- status bar and view label ----

    def _update_frame_label(self) -> None:
        load = self._load
        if load is None:
            self.frame_label.setText("frame — · unit —")
            return
        if load.frame == "fragment_local_mm":
            self.frame_label.setText(f"frame {load.frame} · unit {load.unit}")
        else:
            self.frame_label.setText(
                f"frame {load.frame} · unit {load.unit} · calibration absent"
            )

    def _update_view_label(self) -> None:
        self.zoom_label.setText(f"zoom {round(self.canvas.zoom() * 100)}%")

    # ---- list helpers (same contract as the review window) ----

    def _fill(self, lines: tuple[str, ...], join_ids: tuple[uuid.UUID, ...]) -> None:
        self.hypotheses.blockSignals(True)
        self.hypotheses.clear()
        if not join_ids:
            for line in lines:
                self.hypotheses.addItem(line)
        else:
            if len(lines) != len(join_ids):
                raise ValueError("Each hypothesis line cites one join.")
            for line, join_id in zip(lines, join_ids, strict=True):
                item = QListWidgetItem(line)
                item.setData(Qt.ItemDataRole.UserRole, str(join_id))
                self.hypotheses.addItem(item)
        self.hypotheses.blockSignals(False)

    def _select(self, join_id: str) -> None:
        for index in range(self.hypotheses.count()):
            item = self.hypotheses.item(index)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == join_id:
                self.hypotheses.setCurrentRow(index)
                return
        self._on_selected()

    def _selected_id(self) -> uuid.UUID | None:
        item = self.hypotheses.currentItem()
        if item is None:
            return None
        stored = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(stored, str) or stored == "":
            return None
        return uuid.UUID(stored)

    def _refresh_pool(self) -> None:
        self.pool.clear()
        for image in self._images:
            self.pool.addItem(f"{image.label}  {image.path}")

    def _add_image(self) -> None:
        label = self.label_field.text().strip()
        if label == "":
            self.status_label.setText("A fragment label is required.")
            return
        selected, _chosen = QFileDialog.getOpenFileName(
            self,
            "Fragment image",
            "",
            "Images (*.tif *.tiff *.png *.jpg *.jpeg)",
        )
        if selected == "":
            return
        self.add_pool_image(label, Path(selected))

    def _remove_image(self) -> None:
        row = self.pool.currentRow()
        if row < 0:
            return
        del self._images[row]
        self._refresh_pool()

    def _remember_thread(self) -> None:
        thread = self._thread
        if thread is not None:
            self.last_load_thread_id = thread.thread_id

    def _set_busy(self, busy: bool) -> None:
        self.rank_button.setEnabled(not busy)


def _int_field(text: str, label: str) -> int:
    try:
        return int(text.strip())
    except ValueError as exc:
        raise ValueError(f"{label} is an integer.") from exc


def _float_field(text: str, label: str) -> float:
    try:
        return float(text.strip())
    except ValueError as exc:
        raise ValueError(f"{label} is a number.") from exc


def _optional_mount_field(text: str) -> str | None:
    """Empty omits the mount rule. Any other token is validated on the request."""
    stripped = text.strip()
    if stripped == "":
        return None
    return stripped


def _optional_float_field(text: str, label: str) -> float | None:
    """Empty means absent: the rank stays in source pixels."""
    stripped = text.strip()
    if stripped == "":
        return None
    try:
        return float(stripped)
    except ValueError as exc:
        raise ValueError(f"{label} is a number.") from exc


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(argv: Sequence[str] | None = None) -> int:
    """Show the workbench window. Image flags, when present, start one load."""
    args = _parser().parse_args(None if argv is None else list(argv))
    try:
        review_count = require_review_count(args.n)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    app = QApplication(["prw-workbench"])
    window = WorkbenchWindow(theme_mode=args.theme, executor=args.executor)
    window.set_parameters(
        foreground_threshold=args.foreground_threshold,
        border_mount_treatment=args.border_mount_treatment,
        pixels_per_mm=args.pixels_per_mm,
        uncertainty=args.uncertainty,
        minimum_edge_length_mm=args.minimum_edge_length_mm,
        code_version=args.code_version,
        review_count=review_count,
    )
    for label, raw_path in args.images:
        window.add_pool_image(label, Path(raw_path))
    window.show()
    if args.images:
        window.rank()
    return int(app.exec())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prw-workbench",
        description=(
            "Open the dock-layout workbench: a pixel canvas of the fragment "
            "pool with outline and join overlay layers, a fragment library, "
            "a ranked join list, and an inspector. The list is the top N of "
            "the physical order. The default N is 10. The command is "
            "unfrozen and is not a stable interface. Rank 1 is a "
            "hypothesis. Omit --pixels-per-mm and --uncertainty to list the "
            "top N in source pixels; calibration is absent and no "
            "millimetre scale is invented. --border-mount-treatment is "
            "the segmentation parameter prw rank already accepts. Omit "
            "it and the threshold mask is unchanged."
        ),
    )
    parser.add_argument(
        "--image",
        action="append",
        nargs=2,
        default=[],
        metavar=("LABEL", "PATH"),
        dest="images",
        help="One pool image: a label and an existing path. Repeat to add another.",
    )
    parser.add_argument("--foreground-threshold", type=int, default=1)
    parser.add_argument(
        "--border-mount-treatment",
        default=None,
        choices=(NOT_ABOVE_FRAME_SPLIT, FRAME_MODE_SUPPORT),
        help=(
            "Reclassify a mounted border as background, the same parameter "
            "prw rank passes to segmentation. not_above_frame_split uses "
            "the frame Otsu split. frame_mode_support uses the frame mode "
            "plus its recorded offset and drops shallow residue. Omit to "
            "leave the threshold mask unchanged."
        ),
    )
    parser.add_argument(
        "--pixels-per-mm",
        type=float,
        default=None,
        help=(
            "Caller-supplied measured scale, supplied together with "
            "--uncertainty. Omit both to rank in source pixels: calibration "
            "is absent and no millimetre scale is invented."
        ),
    )
    parser.add_argument(
        "--uncertainty",
        type=float,
        default=None,
        help="Scale uncertainty, supplied together with --pixels-per-mm.",
    )
    parser.add_argument(
        "--minimum-edge-length-mm",
        type=float,
        default=0.0,
        help="Applies only when --pixels-per-mm is measured.",
    )
    parser.add_argument("--code-version", default=__version__)
    parser.add_argument(
        "--n",
        type=int,
        default=HUMAN_REVIEW_COUNT,
        help=(
            "How many hypotheses to list from the start of the physical "
            "order. Default 10. This does not change the score."
        ),
    )
    parser.add_argument(
        "--theme",
        choices=modes(),
        default=DEFAULT_MODE,
        help=(
            "Color mode of the token-driven stylesheet in prw.ui: light or "
            "dark. Default light. Both modes keep text contrast at 4.5:1 or "
            "better."
        ),
    )
    parser.add_argument(
        "--executor",
        choices=("thread", "process"),
        default="thread",
        help=(
            "Where a rank runs. thread uses the Qt worker thread and is "
            "the default. process runs the rank in a child process "
            "(python -m prw.worker) and decodes pixels off the UI thread. "
            "The default launch stays the Qt thread."
        ),
    )
    return parser
