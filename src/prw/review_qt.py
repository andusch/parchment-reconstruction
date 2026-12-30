"""Qt shell for ranked join hypotheses.

The window is composed from the token-driven blocks in ``prw.ui`` (the
component registry cataloged in ``prw.ui.registry``); every color comes
from ``prw.ui.tokens`` through the central theme service ``prw.ui.theme``.
The widgets call ``prw.review``. They do not score joins. Rank runs on a
Qt thread because ADR-0005 keeps that work off the UI thread. One rank runs
at a time, and closing the window waits for it. Cancellation and a worker
process stay [Q-ENG-06](../../docs/OPEN_QUESTIONS.md#q-eng-06).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import threading
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QMainWindow,
    QVBoxLayout,
    QWidget,
)

from prw import __version__
from prw.join_rank import HUMAN_REVIEW_COUNT, require_review_count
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
    load_ranked_joins,
    review_list_heading,
    row_line,
)
from prw.synthetic_tear import generate_synthetic_leaf
from prw.ui.components import (
    BannerCard,
    DangerButton,
    Field,
    GhostButton,
    HypothesisList,
    LabeledField,
    ListHeading,
    MetaLine,
    NoteCard,
    Panel,
    PlacementCanvas,
    PoolList,
    PrimaryButton,
    StatusLine,
)
from prw.ui.qt_exit import install_hard_exit
from prw.ui.theme import apply_theme, modes
from prw.ui.tokens import DEFAULT_MODE, SPACE

install_hard_exit()


class _RankThread(QThread):
    """One rank call. The UI thread does not enter ``load_ranked_joins``."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, request: RankRequest) -> None:
        super().__init__()
        self._request = request
        self.thread_id = 0

    def run(self) -> None:
        self.thread_id = threading.get_ident()
        try:
            outcome = load_ranked_joins(self._request)
        except (OSError, ValueError, RecursionError) as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(outcome)


class ReviewWindow(QMainWindow):
    """Lists ranked join hypotheses and a placement sketch of the selection."""

    settled = Signal()

    def __init__(self, theme_mode: str = DEFAULT_MODE) -> None:
        super().__init__()
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, theme_mode)
        self.setWindowTitle("Ranked join hypotheses")
        self.last_rank_thread_id = 0
        self._images: list[PoolImage] = []
        self._session: ReviewSession | None = None
        self._thread: _RankThread | None = None
        self._demo: tempfile.TemporaryDirectory[str] | None = None
        self._review_count = HUMAN_REVIEW_COUNT

        self.banner = BannerCard(REVIEW_BANNER)
        self.decision_note = NoteCard(DECISION_NOTE)
        self.outlines = MetaLine("No outline was loaded.")
        self.status = StatusLine("Add images, then rank joins.")
        self.caption = QLabel("")
        self.caption.setWordWrap(True)
        self.legend = QLabel("Select a hypothesis to see a placement sketch.")
        self.legend.setWordWrap(True)

        self.pool = PoolList()
        self.hypotheses = HypothesisList()
        self.hypotheses.currentItemChanged.connect(self._selection_changed)
        self.placement_view = PlacementCanvas()

        self.label_field = Field("fragment label")
        self._parameter_fields: list[LabeledField] = []
        self.threshold = self._field("Foreground threshold", "1")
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
        reject = DangerButton("Reject hypothesis")
        reject.clicked.connect(lambda: self._decide("reject"))
        keep = GhostButton("Keep as hypothesis")
        keep.clicked.connect(lambda: self._decide("accept"))
        defer = GhostButton("Defer")
        defer.clicked.connect(lambda: self._decide("defer"))

        pool_panel = Panel("Fragment pool")
        pool_panel.add(self.label_field)
        pool_panel.add_row(add_image, remove_image)
        pool_panel.add(self.pool, stretch=1)

        parameters = Panel("Rank parameters")
        for box in self._parameter_fields:
            parameters.add(box)
        parameters.add(self.rank_button)
        parameters.add(synthetic)

        hypotheses_panel = Panel("Hypotheses")
        self.list_heading = ListHeading("Ranked join hypotheses")
        hypotheses_panel.add(self.list_heading)
        hypotheses_panel.add(self.hypotheses, stretch=1)
        hypotheses_panel.add_row(reject, keep, defer)

        placement_panel = Panel("Placement sketch")
        placement_panel.add(self.legend)
        placement_panel.add(self.placement_view, stretch=1)
        placement_panel.add(self.caption)

        body = QHBoxLayout()
        body.setSpacing(SPACE[2])
        body.addWidget(pool_panel, stretch=1)
        body.addWidget(parameters, stretch=1)
        body.addWidget(hypotheses_panel, stretch=2)
        body.addWidget(placement_panel, stretch=2)

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(SPACE[3], SPACE[3], SPACE[3], SPACE[3])
        layout.setSpacing(SPACE[1])
        layout.addWidget(self.banner)
        layout.addWidget(self.decision_note)
        layout.addWidget(self.outlines)
        layout.addWidget(self.status)
        layout.addLayout(body, stretch=1)
        self.setCentralWidget(root)
        self.resize(1200, 760)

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
    ) -> None:
        self.threshold.setText(str(foreground_threshold))
        self.pixels_per_mm.setText("" if pixels_per_mm is None else str(pixels_per_mm))
        self.uncertainty.setText("" if uncertainty is None else str(uncertainty))
        self.minimum_edge.setText(str(minimum_edge_length_mm))
        self.code_version.setText(code_version)
        self._review_count = require_review_count(review_count)

    def add_pool_image(self, label: str, path: Path) -> None:
        self._images.append(PoolImage(label=label, path=path))
        self._refresh_pool()

    def rank(self) -> None:
        """Start one rank on a worker thread."""
        if self._thread is not None and self._thread.isRunning():
            return
        try:
            request = self._request()
        except ValueError as exc:
            self.status.setText(str(exc))
            self.settled.emit()
            return
        self._set_busy(True)
        self.status.setText("Ranking joins off the review thread.")
        thread = _RankThread(request)
        thread.succeeded.connect(self._on_ranked)
        thread.failed.connect(self._on_rank_failed)
        thread.finished.connect(self._on_rank_finished)
        self._thread = thread
        thread.start()

    def load_synthetic_pair(self) -> None:
        """Write a disposable synthetic leaf outside the checkout and rank two pieces.

        The leaf's ``benchmarks/`` directory is not passed to rank.
        """
        if self._thread is not None and self._thread.isRunning():
            return
        if self._demo is not None:
            self._demo.cleanup()
        self._demo = tempfile.TemporaryDirectory(prefix="prw-review-")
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
            self.status.setText("The synthetic leaf did not write two fragment images.")
            self.settled.emit()
            return
        # The usage guide ranks the first and third sorted fragment files.
        # Some other pairs share a chord id, which the ranker refuses.
        second = fragments[2] if len(fragments) >= 3 else fragments[1]
        self._images = [
            PoolImage(label="piece-a", path=fragments[0]),
            PoolImage(label="piece-b", path=second),
        ]
        self._refresh_pool()
        self.rank()

    def closeEvent(self, event: QCloseEvent) -> None:
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.wait()
        if self._demo is not None:
            self._demo.cleanup()
            self._demo = None
        event.accept()

    def _request(self) -> RankRequest:
        if not self._images:
            raise ValueError("A pool image is one label and one existing path.")
        return RankRequest(
            images=tuple(self._images),
            foreground_threshold=_int_field(
                self.threshold.text(), "foreground_threshold"
            ),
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

    def _on_ranked(self, outcome: object) -> None:
        self._remember_thread()
        if isinstance(outcome, ReviewFailure):
            self._session = None
            self._show_failure(outcome)
        elif isinstance(outcome, ReviewSession):
            self._show_session(outcome)
        else:
            raise TypeError("Rank returned an unknown record.")
        self.settled.emit()

    def _on_rank_failed(self, message: str) -> None:
        self._remember_thread()
        self._session = None
        self.list_heading.setText("Ranked join hypotheses")
        self.status.setText(message)
        self._fill((message,), ())
        self._on_selected()
        self.settled.emit()

    def _on_rank_finished(self) -> None:
        if self.status.text() == "Ranking joins off the review thread.":
            self.status.setText("Rank stopped before a result.")
            self.settled.emit()
        self._set_busy(False)

    def _show_session(self, session: ReviewSession) -> None:
        self._session = session
        self.banner.setText(session.banner())
        self.decision_note.setText(session.decision_note())
        self.outlines.setText(session.outline_line())
        self._show_ranked_list(session)
        self.status.setText("Ranked hypotheses.")
        rows = session.rows()
        if rows:
            self._select(str(rows[0].join_id))
        else:
            self._on_selected()

    def _show_failure(self, failure: ReviewFailure) -> None:
        self.banner.setText(REVIEW_BANNER)
        self.decision_note.setText(DECISION_NOTE)
        self.list_heading.setText("Ranked join hypotheses")
        self.outlines.setText("No outline was loaded.")
        line = failure_line(failure)
        self.status.setText(line)
        self._fill((line,), ())
        self._on_selected()

    def _decide(self, decision: DecisionWord) -> None:
        session = self._session
        join_id = self._selected_id()
        if session is None or join_id is None:
            self.status.setText("Select a hypothesis.")
            return
        session.decide(
            join_id,
            decision,
            actor=LOCAL_OPERATOR,
            decided_at=_utc_now(),
        )
        self._show_ranked_list(session)
        self._select(str(join_id))
        self.status.setText(
            "Recorded a validation decision. The other hypotheses stay."
        )

    def _show_ranked_list(self, session: ReviewSession) -> None:
        """List the same top-N prefix ``prw rank`` prints.

        The session still holds every join. Rank numbers stay the positions
        in the full physical order.
        """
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
            self.legend.setText("Select a hypothesis to see a placement sketch.")
            self.caption.setText("")
            self.placement_view.set_sketch(None)
            return
        sketch = session.placement(join_id)
        self.caption.setText(sketch.caption)
        self.legend.setText(
            f"{sketch.moved_label} moved by the stored pose onto "
            f"{sketch.anchor_label}. Epistemic class {sketch.epistemic_class}."
        )
        self.placement_view.set_sketch(sketch)

    def _selection_changed(
        self,
        _current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        self._on_selected()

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
            self.status.setText("A fragment label is required.")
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
            self.last_rank_thread_id = thread.thread_id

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
    """Show the window. Image flags, when present, start one rank."""
    args = _parser().parse_args(None if argv is None else list(argv))
    try:
        review_count = require_review_count(args.n)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    app = QApplication(["prw-review"])
    window = ReviewWindow(theme_mode=args.theme)
    window.set_parameters(
        foreground_threshold=args.foreground_threshold,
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
        prog="prw-review",
        description=(
            "Show ranked join hypotheses. The list is the top N of the "
            "physical order. The default N is 10. The command is unfrozen "
            "and is not a stable interface. Rank 1 is a hypothesis. Omit "
            "--pixels-per-mm and --uncertainty to list the top N in source "
            "pixels; calibration is absent and no millimetre scale is "
            "invented."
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
        "--pixels-per-mm",
        type=float,
        default=None,
        help=(
            "Caller-supplied measured scale, supplied together with "
            "--uncertainty. Omit both to list the top N in source pixels: "
            "calibration is absent and no millimetre scale is invented."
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
    return parser
