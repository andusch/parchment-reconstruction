"""Composable UI blocks for the Qt shell.

Each class here is one entry in ``prw.ui.registry``. Blocks set only a
variant property or an object name; every color, radius, and size comes
from the stylesheet built out of ``prw.ui.tokens``. Blocks never call
``setStyleSheet`` and never hard-code a hex value.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPaintEvent, QPen, QPolygonF
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from prw.review import PlacementSketch
from prw.ui import theme
from prw.ui.tokens import SPACE

type Point = tuple[float, float]


class Panel(QWidget):
    """Card container: border, radius, and an 8pt-rhythm padded layout."""

    def __init__(self, title: str | None = None) -> None:
        super().__init__()
        self.setProperty("panel", "card")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(SPACE[3], SPACE[3], SPACE[3], SPACE[3])
        self._layout.setSpacing(SPACE[1])
        self.title_label: SectionTitle | None = None
        if title is not None:
            self.title_label = SectionTitle(title)
            self._layout.addWidget(self.title_label)

    def add(self, widget: QWidget, stretch: int = 0) -> None:
        self._layout.addWidget(widget, stretch=stretch)

    def add_row(self, *widgets: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(SPACE[1])
        for widget in widgets:
            row.addWidget(widget)
        self._layout.addLayout(row)
        return row


class SectionTitle(QLabel):
    """Small label above a panel section."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setProperty("role", "section")


class MetaLine(QLabel):
    """Secondary one-line metadata (outline summary, status)."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.setProperty("role", "meta")
        self.setWordWrap(True)


class StatusLine(MetaLine):
    """The status line at the top of the window body."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.setObjectName("status")


class BannerCard(QLabel):
    """Accent-tinted banner carrying the hypothesis-class warning."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.setObjectName("banner")
        self.setProperty("kind", "banner")
        self.setWordWrap(True)


class NoteCard(QLabel):
    """Muted card carrying the decision note."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.setProperty("kind", "note")
        self.setWordWrap(True)


class ListHeading(QLabel):
    """Serif heading above the hypothesis list."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.setObjectName("listHeading")
        self.setWordWrap(True)


class Button(QPushButton):
    """Base button: pointer cursor, token-driven variant via QSS."""

    def __init__(self, text: str, variant: str = "default") -> None:
        super().__init__(text)
        self.setProperty("variant", variant)
        self.setCursor(Qt.CursorShape.PointingHandCursor)


class PrimaryButton(Button):
    """The one primary action on the screen."""

    def __init__(self, text: str) -> None:
        super().__init__(text, variant="primary")


class DangerButton(Button):
    """Destructive action, visually separated from the primary one."""

    def __init__(self, text: str) -> None:
        super().__init__(text, variant="danger")


class GhostButton(Button):
    """Subordinate action."""

    def __init__(self, text: str) -> None:
        super().__init__(text, variant="ghost")


class Field(QLineEdit):
    """Single-line input. The label is a separate ``SectionTitle``."""

    def __init__(self, placeholder: str = "") -> None:
        super().__init__()
        if placeholder:
            self.setPlaceholderText(placeholder)


class LabeledField(QWidget):
    """A visible label above its input (never placeholder-only)."""

    def __init__(self, label: str, placeholder: str = "") -> None:
        super().__init__()
        self.field = Field(placeholder)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE[0])
        layout.addWidget(SectionTitle(label))
        layout.addWidget(self.field)


class HypothesisList(QListWidget):
    """Monospace ranked-hypothesis rows."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("hypotheses")
        self.setSpacing(2)


class PoolList(QListWidget):
    """Fragment-pool rows."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("pool")
        self.setSpacing(2)


class PlacementCanvas(QWidget):
    """Polygon sketch in the rank's frame, painted on a paper card.

    ``fragment_local_mm`` and ``source_pixels`` are both +x right and +y
    down, and so is this widget. Colors come from the active palette, so
    the sketch stays legible in both themes.
    """

    def __init__(self) -> None:
        super().__init__()
        self._sketch: PlacementSketch | None = None
        self.setMinimumSize(280, 220)

    def set_sketch(self, sketch: PlacementSketch | None) -> None:
        self._sketch = sketch
        self.update()

    def sketch(self) -> PlacementSketch | None:
        return self._sketch

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        colors = theme.current_palette()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(colors.paper))
        painter.setPen(QPen(QColor(colors.border), 1))
        painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        sketch = self._sketch
        if sketch is None:
            painter.end()
            return
        points = (
            *sketch.anchor_polygon,
            *sketch.moved_polygon,
            *sketch.anchor_edge,
            *sketch.moved_edge,
        )
        if not points:
            painter.end()
            return
        min_x = min(point[0] for point in points)
        min_y = min(point[1] for point in points)
        span_x = max(max(point[0] for point in points) - min_x, 1e-6)
        span_y = max(max(point[1] for point in points) - min_y, 1e-6)
        margin = SPACE[3]
        width = max(self.width() - 2 * margin, 1)
        height = max(self.height() - 2 * margin, 1)
        scale = min(width / span_x, height / span_y)

        def map_point(point: Point) -> QPointF:
            return QPointF(
                margin + (point[0] - min_x) * scale,
                margin + (point[1] - min_y) * scale,
            )

        painter.setPen(QPen(QColor(colors.anchor), 2))
        painter.setBrush(QColor(colors.anchor + "33"))
        painter.drawPolygon(_polygon(sketch.anchor_polygon, map_point))
        painter.setPen(QPen(QColor(colors.moved), 2))
        painter.setBrush(QColor(colors.moved + "33"))
        painter.drawPolygon(_polygon(sketch.moved_polygon, map_point))
        painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        painter.setPen(QPen(QColor(colors.anchor), 3))
        painter.drawPolyline(_polygon(sketch.anchor_edge, map_point))
        painter.setPen(QPen(QColor(colors.moved), 3))
        painter.drawPolyline(_polygon(sketch.moved_edge, map_point))
        painter.end()


def _polygon(
    vertices: tuple[Point, ...],
    map_point: Callable[[Point], QPointF],
) -> QPolygonF:
    drawn = QPolygonF()
    for vertex in vertices:
        drawn.append(map_point(vertex))
    return drawn
