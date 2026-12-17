"""Working reconstructions dock.

The dock lists named hypotheses stored in the open project. Saving the
selected assembly head appends one row. A rename appends another row and
leaves the earlier one. The ranked join list is not replaced and no
alternative is deleted.

The dock is hidden until the View menu shows it. It does not edit readings.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDockWidget, QListWidgetItem, QVBoxLayout, QWidget

from prw.reconstruction_log import (
    commit_working_reconstruction,
    load_working_reconstructions,
)
from prw.reconstructions import (
    WorkingReconstruction,
    renamed_working_reconstruction,
    working_reconstruction_label,
)
from prw.review import LOCAL_OPERATOR
from prw.schema import StoreError
from prw.store import ProjectStore
from prw.ui.components import (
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

RECONSTRUCTION_REMINDER = (
    "A working reconstruction is a hypothesis. It does not replace the "
    "ranked joins. Rank 1 is not a mate."
)
EMPTY_RECONSTRUCTIONS = "No working reconstruction is recorded."
OPEN_PROJECT = "Open a project before recording a working reconstruction."
SELECT_ASSEMBLY = (
    "Select an assembly hypothesis before recording a working reconstruction."
)
SELECT_RECONSTRUCTION = "Select a working reconstruction hypothesis."
NOT_IN_LIST = (
    "That assembly hypothesis is not in the current assembly list. "
    "The ranked joins stay."
)
CONTESTED_NOTE = "This assembly hypothesis is contested."


class ReconstructionsDock(QDockWidget):
    """Hidden until the View menu shows it. A write is one stored row."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        session_id: str,
        assembly_head: Callable[[], uuid.UUID | None],
        show_assembly: Callable[[uuid.UUID], bool] | None = None,
        assembly_status: Callable[[uuid.UUID], str | None] | None = None,
    ) -> None:
        super().__init__("Working reconstructions", parent)
        if not isinstance(session_id, str) or session_id.strip() == "":
            raise ValueError("session_id is required.")
        if not callable(assembly_head):
            raise TypeError("assembly_head returns the selected assembly id.")
        self.setObjectName("reconstructionsDock")
        self._session_id = session_id
        self._assembly_head = assembly_head
        self._show_assembly = show_assembly
        self._assembly_status = assembly_status
        self._project: ProjectStore | None = None
        self._rows: tuple[WorkingReconstruction, ...] = ()

        self.reminder = NoteCard(RECONSTRUCTION_REMINDER)
        self.name_field = LabeledField("Name")
        self.name_field.setObjectName("workingReconstructionName")
        self.save_button = PrimaryButton("Save working reconstruction")
        self.save_button.clicked.connect(self.save)
        self.rename_button = GhostButton("Rename")
        self.rename_button.clicked.connect(self.rename)
        self.reopen_button = GhostButton("Reopen")
        self.reopen_button.clicked.connect(self.reopen)
        self.list_heading = ListHeading("Working reconstruction hypotheses")
        self.hypotheses = HypothesisList()
        self.hypotheses.setObjectName("workingReconstructionList")
        self.hypotheses.currentItemChanged.connect(self._on_selected)
        self.detail = MetaLine(RECONSTRUCTION_REMINDER)
        self.detail.setWordWrap(True)
        self.status = MetaLine(OPEN_PROJECT)
        self.status.setWordWrap(True)

        panel = Panel("Working reconstruction hypotheses")
        panel.add(self.reminder)
        panel.add(self.name_field)
        panel.add(self.save_button)
        panel.add_row(self.rename_button, self.reopen_button)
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
        self._fill_rows()

    def set_project(self, store: ProjectStore | None) -> None:
        """Load rows from ``store``. ``None`` clears the list."""
        if store is not None and not isinstance(store, ProjectStore):
            raise TypeError("A working reconstruction is read from a ProjectStore.")
        self._project = store
        if store is None:
            self._rows = ()
            self._fill_rows()
            self.status.setText(OPEN_PROJECT)
            return
        try:
            self._rows = load_working_reconstructions(store)
        except (StoreError, ValueError, TypeError) as exc:
            self._rows = ()
            self._fill_rows()
            self.status.setText(str(exc))
            return
        self._fill_rows()
        self.status.setText(RECONSTRUCTION_REMINDER)

    def save(self) -> None:
        """Append the current assembly head under the name in the field."""
        self._record(self._assembly_head())

    def rename(self) -> None:
        """Append a new name for the selected row. The selected row stays."""
        earlier = self._selected()
        if earlier is None:
            self.status.setText(SELECT_RECONSTRUCTION)
            return
        project = self._project
        if project is None:
            self.status.setText(OPEN_PROJECT)
            return
        try:
            revised = renamed_working_reconstruction(
                earlier,
                name=self.name_field.field.text(),
                created_at=_utc_now(),
                operator_id=LOCAL_OPERATOR,
                session_id=self._session_id,
            )
            commit_working_reconstruction(project, revised, actor=LOCAL_OPERATOR)
        except (StoreError, ValueError, TypeError) as exc:
            self.status.setText(str(exc))
            return
        self._reload(select=revised.id)
        self.status.setText(working_reconstruction_label(revised.name))

    def reopen(self) -> None:
        """Show the cited assembly hypothesis. The ranked joins stay."""
        selected = self._selected()
        if selected is None:
            self.status.setText(SELECT_RECONSTRUCTION)
            return
        show = self._show_assembly
        if show is None:
            self.status.setText(working_reconstruction_label(selected.name))
            return
        try:
            shown = show(selected.assembly_id)
        except (TypeError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        label = working_reconstruction_label(selected.name)
        if shown:
            self.status.setText(label)
            return
        self.status.setText(f"{label} {NOT_IN_LIST}")

    def _record(self, assembly_id: uuid.UUID | None) -> None:
        project = self._project
        if project is None:
            self.status.setText(OPEN_PROJECT)
            return
        if assembly_id is None:
            self.status.setText(SELECT_ASSEMBLY)
            return
        if not isinstance(assembly_id, uuid.UUID):
            self.status.setText(SELECT_ASSEMBLY)
            return
        try:
            row = WorkingReconstruction.create(
                name=self.name_field.field.text(),
                assembly_id=assembly_id,
                chosen_reading_ids=None,
                operator_id=LOCAL_OPERATOR,
                session_id=self._session_id,
                supersedes_id=None,
                created_at=_utc_now(),
            )
            commit_working_reconstruction(project, row, actor=LOCAL_OPERATOR)
        except (StoreError, ValueError, TypeError) as exc:
            self.status.setText(str(exc))
            return
        self._reload(select=row.id)
        self.status.setText(working_reconstruction_label(row.name))

    def _reload(self, *, select: uuid.UUID) -> None:
        project = self._project
        if project is None:
            return
        self._rows = load_working_reconstructions(project)
        self._fill_rows()
        self._select(select)

    def _fill_rows(self) -> None:
        self.hypotheses.clear()
        if not self._rows:
            self.hypotheses.addItem(EMPTY_RECONSTRUCTIONS)
            self.detail.setText(RECONSTRUCTION_REMINDER)
            return
        for row in self._rows:
            item = QListWidgetItem(working_reconstruction_label(row.name))
            item.setData(Qt.ItemDataRole.UserRole, str(row.id))
            self.hypotheses.addItem(item)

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
            self.detail.setText(RECONSTRUCTION_REMINDER)
            return
        self.detail.setText(self._detail(row))

    def _detail(self, row: WorkingReconstruction) -> str:
        text = (
            f"{working_reconstruction_label(row.name)} "
            f"Assembly hypothesis {row.assembly_id}."
        )
        status = self._status(row.assembly_id)
        if status == "contested":
            text = f"{text} {CONTESTED_NOTE}"
        return text

    def _status(self, assembly_id: uuid.UUID) -> str | None:
        lookup = self._assembly_status
        if lookup is None:
            return None
        found = lookup(assembly_id)
        if found is None:
            return None
        return str(found)

    def _selected(self) -> WorkingReconstruction | None:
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
            if row.id == row_id:
                return row
        return None


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
