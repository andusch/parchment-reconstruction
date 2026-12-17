"""Readings dock.

The dock lists the readings stored for one fragment. Each row shows the
anchor, the line, the text, class ``interpretation``, the producer, the
text status, and a validation word when a decision exists. Readings are
unranked. Recording a human reading appends a row. Accept, reject, and
defer append a validation decision and leave the reading's class, producer,
and text status in place. A correction is a new row. The earlier reading
stays.

The dock is hidden until the View menu shows it. It does not run
recognition and it does not download a model.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDockWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from prw.reading_log import (
    commit_human_reading,
    grapheme_inputs,
    load_reading_rows,
    parse_ink_region,
)
from prw.readings_view import ReadingRow, readings_heading
from prw.review import LOCAL_OPERATOR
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
from prw.validation import commit_validation, load_validation_log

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


class ReadingsDock(QDockWidget):
    """Hidden until the View menu shows it. A write is one stored row."""

    def __init__(self, parent: QWidget | None = None, *, session_id: str) -> None:
        super().__init__("Readings", parent)
        if not isinstance(session_id, str) or session_id.strip() == "":
            raise ValueError("session_id is required.")
        self.setObjectName("readingsDock")
        self._session_id = session_id
        self._project: ProjectStore | None = None
        self._rows: tuple[ReadingRow, ...] = ()

        self.reminder = NoteCard(readings_heading())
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
