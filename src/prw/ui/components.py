"""Composable UI blocks for the Qt shell.

Each class here is one entry in ``prw.ui.registry``. Blocks set only a
variant property or an object name; every color, radius, and size comes
from the stylesheet built out of ``prw.ui.tokens``. Blocks never call
``setStyleSheet`` and never hard-code a hex value.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFontMetrics,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QPolygonF,
    QResizeEvent,
    QShowEvent,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSlider,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from prw.assembly_view import PageFrameSketch, PagePlacement, placement_at
from prw.drawn_lines import (
    NEEDS_MEASURED_SCALE,
    NO_POOL,
    SHORT_BASELINE,
    HandDrawnLine,
    hand_drawn_line,
)
from prw.review import PlacementSketch, ReviewSession
from prw.ui import theme
from prw.ui.tokens import SPACE, TARGET_MIN_HEIGHT, Palette
from prw.workbench import (
    Pose,
    WorkbenchLoad,
    derive_pose,
    nice_scale_length,
    pixel_to_rank_translation,
)
from prw.workbench import (
    scale_bar_text as _scale_bar_text,
)

type Point = tuple[float, float]

LAYER_NAMES: tuple[str, ...] = ("fragments", "outlines", "joins", "assemblies")
MIN_ZOOM = 0.05
MAX_ZOOM = 64.0
ZOOM_STEP = 1.15
SCALE_BAR_TARGET_PX = 120.0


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


# Horizontal padding on ``QListWidget::item`` in the token stylesheet.
_ROW_PAD_X = 8
_ROW_PAD_Y = 5


def hypothesis_display_lines(
    text: str,
    max_width: int,
    metrics: QFontMetrics,
) -> tuple[str, ...]:
    """Wrap one hypothesis row so each painted line fits ``max_width``.

    ``row_line`` separates fields with two spaces. A field stays whole,
    including ``status proposed`` and the hypothesis label, when it fits
    the column. A string with no field break wraps on spaces. No field is
    elided.
    """
    if text == "":
        return ("",)
    if max_width <= 0:
        return (text,)
    fields = text.split("  ")
    if len(fields) == 1:
        return _wrap_on_spaces(text, max_width, metrics)
    lines: list[str] = []
    current = ""
    for field in fields:
        proposed = field if current == "" else f"{current}  {field}"
        overflows = current != "" and metrics.horizontalAdvance(proposed) > max_width
        if overflows:
            lines.append(current)
            current = field
        else:
            current = proposed
    if current != "":
        lines.append(current)
    fitted: list[str] = []
    for line in lines:
        if metrics.horizontalAdvance(line) <= max_width:
            fitted.append(line)
        else:
            fitted.extend(_wrap_on_spaces(line, max_width, metrics))
    return tuple(fitted)


def _wrap_on_spaces(
    text: str,
    max_width: int,
    metrics: QFontMetrics,
) -> tuple[str, ...]:
    words = [word for word in text.split(" ") if word != ""]
    if not words:
        return ("",)
    lines: list[str] = []
    current = ""
    for word in words:
        proposed = word if current == "" else f"{current} {word}"
        overflows = current != "" and metrics.horizontalAdvance(proposed) > max_width
        if overflows:
            lines.append(current)
            current = word
        else:
            current = proposed
    if current != "":
        lines.append(current)
    return tuple(lines)


class _HypothesisRowDelegate(QStyledItemDelegate):
    """Paints a hypothesis row wrapped to the list column."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        painter.save()
        style.drawControl(
            QStyle.ControlElement.CE_ItemViewItem,
            opt,
            painter,
            widget,
        )
        width = _column_width(opt)
        metrics = opt.fontMetrics
        lines = hypothesis_display_lines(text, width, metrics)
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        role = (
            QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        )
        painter.setFont(opt.font)
        painter.setPen(opt.palette.color(role))
        line_height = metrics.lineSpacing()
        top = opt.rect.top() + _ROW_PAD_Y
        left = opt.rect.left() + _ROW_PAD_X
        for line in lines:
            painter.drawText(
                QRect(left, top, width, line_height),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                line,
            )
            top += line_height
        painter.restore()

    def sizeHint(
        self,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> QSize:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        width = _column_width(opt)
        metrics = opt.fontMetrics
        lines = hypothesis_display_lines(text, width, metrics)
        line_height = metrics.lineSpacing()
        height = max(
            len(lines) * line_height + _ROW_PAD_Y * 2,
            TARGET_MIN_HEIGHT - 6,
        )
        widget = opt.widget
        if isinstance(widget, QAbstractItemView):
            full = widget.viewport().width()
        else:
            full = width + _ROW_PAD_X * 2
        return QSize(max(full, 1), height)


def _column_width(option: QStyleOptionViewItem) -> int:
    widget = option.widget
    if isinstance(widget, HypothesisList):
        return widget.text_column_width()
    return max(option.rect.width() - _ROW_PAD_X * 2, 1)


class HypothesisList(QListWidget):
    """Monospace ranked-hypothesis rows, wrapped to the column.

    The stored item text is still the one-line ``row_line``. Painting wraps
    on field breaks so rank, the hypothesis label, the fragment pair, the
    physical score, and the status stay visible without a horizontal
    scrollbar.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("hypotheses")
        self.setSpacing(2)
        self.setUniformItemSizes(False)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setItemDelegate(_HypothesisRowDelegate(self))
        self.viewport().installEventFilter(self)

    def text_column_width(self) -> int:
        """Width available for one painted row, inside the item padding."""
        return max(self.viewport().width() - _ROW_PAD_X * 2, 1)

    def display_lines(self, text: str) -> tuple[str, ...]:
        """The lines ``text`` paints at the current column width."""
        return hypothesis_display_lines(
            text,
            self.text_column_width(),
            self.fontMetrics(),
        )

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            watched is self.viewport()
            and isinstance(event, QResizeEvent)
            and event.size().width() != event.oldSize().width()
        ):
            self.scheduleDelayedItemsLayout()
        return super().eventFilter(watched, event)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.scheduleDelayedItemsLayout()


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


def _point_in_polygon(point: Point, polygon: tuple[Point, ...]) -> bool:
    """Even-odd test. A point on an edge counts as inside."""
    if len(polygon) < 3:
        return False
    x_coord, y_coord = point
    inside = False
    previous = polygon[-1]
    for current in polygon:
        x0, y0 = previous
        x1, y1 = current
        if y0 == y1 and y_coord == y0 and min(x0, x1) <= x_coord <= max(x0, x1):
            return True
        crosses = (y0 > y_coord) != (y1 > y_coord)
        if crosses:
            at_x = x0 + (x1 - x0) * (y_coord - y0) / (y1 - y0)
            if x_coord == at_x:
                return True
            if x_coord < at_x:
                inside = not inside
        previous = current
    return inside


@dataclass
class LayerState:
    """One overlay layer's inspector state: visible, opacity, contrast."""

    name: str
    visible: bool = True
    opacity: float = 1.0
    contrast: float = 1.0

    def __post_init__(self) -> None:
        self.opacity = _clamp01(self.opacity, "opacity")
        self.contrast = _clamp01(self.contrast, "contrast")


def _clamp01(value: float, label: str) -> float:
    if not math.isfinite(value) or value < 0.0 or value > 1.0:
        raise ValueError(f"A layer {label} is between 0 and 1.")
    return value


class LayerControls(QWidget):
    """One inspector row: a visibility checkbox plus opacity and contrast.

    Opacity and contrast arrive as fractions in ``[0, 1]`` on the signals.
    """

    visibility_changed = Signal(bool)
    opacity_changed = Signal(float)
    contrast_changed = Signal(float)

    def __init__(self, name: str, caption: str = "") -> None:
        super().__init__()
        self.setObjectName("layerControls")
        self._name = name
        self.checkbox = QCheckBox(name)
        self.checkbox.setChecked(True)
        self.checkbox.toggled.connect(self.visibility_changed)
        opacity_label = QLabel("opacity")
        opacity_label.setProperty("role", "meta")
        contrast_label = QLabel("contrast")
        contrast_label.setProperty("role", "meta")
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(0, 100)
        self.opacity_slider.setValue(100)
        self.opacity_slider.setMinimumWidth(80)
        self.contrast_slider = QSlider(Qt.Orientation.Horizontal)
        self.contrast_slider.setRange(0, 100)
        self.contrast_slider.setValue(100)
        self.contrast_slider.setMinimumWidth(80)
        self.opacity_slider.valueChanged.connect(
            lambda value: self.opacity_changed.emit(value / 100.0)
        )
        self.contrast_slider.valueChanged.connect(
            lambda value: self.contrast_changed.emit(value / 100.0)
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE[1])
        row.addWidget(self.checkbox)
        row.addWidget(opacity_label)
        row.addWidget(self.opacity_slider, stretch=1)
        row.addWidget(contrast_label)
        row.addWidget(self.contrast_slider, stretch=1)
        if caption:
            self.setToolTip(caption)

    def name(self) -> str:
        """The layer this row controls."""
        return self._name


class FragmentCanvas(QWidget):
    """The central canvas: real TIFF pixels with overlay layers.

    The base layer draws every pool fragment's decoded pixels, placed in a
    grid of cells in the rank frame. ``outlines`` draws the session's
    interpretation polygons, ``joins`` draws the selected hypothesis's
    moved fragment (pixels, outline, and both edge chords) posed onto the
    anchor in the anchor's frame, and ``assemblies`` draws the selected
    assembly hypothesis in ``page_global_mm`` with the page-size prior
    rectangles. All colors come from the active palette. Rank 1 is not
    the page.

    World coordinates are rank-frame units (``mm`` when a measured scale
    exists, ``px`` when calibration is absent); the fragment's own frame is
    translated by its cell origin. Pan is left-drag, zoom is the wheel
    anchored at the cursor, and home (double-click, ``0``, or ``H``) fits
    the content. Edit placements is off until a caller turns it on. While
    it is on, a left-drag that starts on a placed fragment reports that
    move and does not pan. The stored assembly is not changed here.
    Draw lines is off until a caller turns it on. While it is on, a left
    click on a fragment adds a vertex in ``fragment_local_mm`` and does
    not pan. A measured scale is required. A claimed resolution is not a
    calibration.
    """

    view_changed = Signal()
    placement_moved = Signal(object, float, float)
    line_drawn = Signal(object)
    draw_notice = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("fragmentCanvas")
        self.setMinimumSize(480, 360)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._load: WorkbenchLoad | None = None
        self._session: ReviewSession | None = None
        self._sketch: PlacementSketch | None = None
        self._pose: Pose | None = None
        self._page: PageFrameSketch | None = None
        self._layers: dict[str, LayerState] = {
            name: LayerState(name) for name in LAYER_NAMES
        }
        self._zoom = 1.0
        self._center: Point = (0.0, 0.0)
        self._images: dict[str, QImage] = {}
        self._contrast_cache: dict[tuple[str, int], QImage] = {}
        self._drag_origin: QPointF | None = None
        self._edit_placements = False
        self._placement_drag: uuid.UUID | None = None
        self._placement_press: Point = (0.0, 0.0)
        self._placement_delta: Point = (0.0, 0.0)
        self._draw_lines = False
        self._half_height_mm = 1.0
        self._stroke_label: str | None = None
        self._stroke: list[Point] = []
        self._drawn: list[HandDrawnLine] = []

    # ---- model ----

    def set_pool(self, load: WorkbenchLoad | None) -> None:
        """Show one loaded pool and fit the view to it; ``None`` clears."""
        self._load = load
        self._session = (
            load.outcome
            if load is not None and isinstance(load.outcome, ReviewSession)
            else None
        )
        self._sketch = None
        self._pose = None
        self._images = (
            {
                raster.label: _gray_image(raster.samples, raster.width, raster.height)
                for raster in load.rasters
            }
            if load is not None
            else {}
        )
        self._contrast_cache = {}
        self._stroke_label = None
        self._stroke = []
        self._drawn = []
        self.home_view()
        self.update()

    def load(self) -> WorkbenchLoad | None:
        """The current pool load, if any."""
        return self._load

    def session(self) -> ReviewSession | None:
        """The rank session inside the current load, if the rank succeeded."""
        return self._session

    def sketch(self) -> PlacementSketch | None:
        """The placement sketch of the selected hypothesis, if any."""
        return self._sketch

    def select_join(self, join_id: uuid.UUID | None) -> None:
        """Draw one hypothesis's pose, or clear the joins layer."""
        session = self._session
        if session is None or join_id is None:
            self._sketch = None
            self._pose = None
            self.update()
            return
        sketch = session.placement(join_id)
        fragments = {item.label: item for item in session.fragments()}
        source = fragments[sketch.moved_label].polygon
        self._pose = derive_pose(source, sketch.moved_polygon)
        self._sketch = sketch
        self.update()

    def show_page_frame(self, sketch: PageFrameSketch | None) -> None:
        """Draw one assembly hypothesis in ``page_global_mm``, or clear it."""
        self._page = sketch
        self.update()

    def page_frame(self) -> PageFrameSketch | None:
        """The assembly layer, when a row is selected."""
        return self._page

    def edit_placements(self) -> bool:
        """Whether a drag on a placed fragment reports a move."""
        return self._edit_placements

    def set_edit_placements(self, enabled: bool) -> None:
        """Turn placement editing on or off. Off keeps left-drag as pan."""
        if not isinstance(enabled, bool):
            raise TypeError("Edit placements is on or off.")
        self._edit_placements = enabled
        if not enabled:
            self._placement_drag = None
            self._placement_press = (0.0, 0.0)
            self._placement_delta = (0.0, 0.0)
            self.unsetCursor()
            self.update()

    def draw_lines(self) -> bool:
        """Whether a click on a fragment adds a line vertex."""
        return self._draw_lines

    def set_draw_lines(self, enabled: bool) -> None:
        """Turn line drawing on or off. Off keeps left-drag as pan."""
        if not isinstance(enabled, bool):
            raise TypeError("Draw lines is on or off.")
        self._draw_lines = enabled
        self._stroke_label = None
        self._stroke = []
        if enabled:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.unsetCursor()
        self.update()

    def set_line_half_height(self, half_height_mm: float) -> None:
        """Half the strip around a baseline, in millimetres."""
        if isinstance(half_height_mm, bool) or not isinstance(
            half_height_mm, int | float
        ):
            raise TypeError(
                "Line half-height is a positive finite number of millimetres."
            )
        number = float(half_height_mm)
        if not math.isfinite(number) or number <= 0:
            raise ValueError(
                "Line half-height is a positive finite number of millimetres."
            )
        self._half_height_mm = number

    def drawn_lines(self) -> tuple[HandDrawnLine, ...]:
        """Finished strokes, in the order they were committed."""
        return tuple(self._drawn)

    def commit_stroke(self) -> HandDrawnLine | None:
        """Store the in-progress baseline as one human line, or report why not."""
        if not self._draw_lines:
            return None
        if self._stroke_label is None or len(self._stroke) < 2:
            self.draw_notice.emit(SHORT_BASELINE)
            return None
        load = self._load
        pixels_per_mm = None if load is None else load.pixels_per_mm
        if load is None or load.frame != "fragment_local_mm" or pixels_per_mm is None:
            self.draw_notice.emit(NEEDS_MEASURED_SCALE)
            return None
        outline = load.pixel_outline(self._stroke_label)
        try:
            line = hand_drawn_line(
                label=self._stroke_label,
                fragment_id=outline.fragment_id,
                baseline_mm=tuple(self._stroke),
                half_height_mm=self._half_height_mm,
                translation=pixel_to_rank_translation(outline.polygon, pixels_per_mm),
                pixels_per_mm=pixels_per_mm,
            )
        except (TypeError, ValueError) as exc:
            self.draw_notice.emit(str(exc))
            return None
        self._drawn.append(line)
        self._stroke_label = None
        self._stroke = []
        self.update()
        self.line_drawn.emit(line)
        return line

    def layers(self) -> tuple[str, ...]:
        """Layer names in inspector order."""
        return LAYER_NAMES

    def layer(self, name: str) -> LayerState:
        """The state of one layer."""
        found = self._layers.get(name)
        if found is None:
            raise ValueError(f"No layer is named {name!r}.")
        return found

    def set_layer_visible(self, name: str, visible: bool) -> None:
        self.layer(name).visible = visible
        self.update()

    def set_layer_opacity(self, name: str, opacity: float) -> None:
        self.layer(name).opacity = _clamp01(opacity, "opacity")
        self.update()

    def set_layer_contrast(self, name: str, contrast: float) -> None:
        self.layer(name).contrast = _clamp01(contrast, "contrast")
        self.update()

    # ---- view ----

    def zoom(self) -> float:
        """The current zoom factor in screen pixels per world unit."""
        return self._zoom

    def center(self) -> Point:
        """The world point at the widget center."""
        return self._center

    def set_view(self, zoom: float, center: Point) -> None:
        """Set the view directly (a test hook); the zoom is clamped."""
        self._zoom = min(max(zoom, MIN_ZOOM), MAX_ZOOM)
        self._center = center
        self.update()
        self.view_changed.emit()

    def zoom_by(self, factor: float) -> None:
        """Zoom by ``factor`` around the widget center."""
        self.zoom_at((self.width() / 2.0, self.height() / 2.0), factor)

    def zoom_at(self, screen: tuple[float, float], factor: float) -> None:
        """Zoom by ``factor`` keeping the world point under ``screen`` fixed."""
        if factor <= 0 or not math.isfinite(factor):
            raise ValueError("A zoom factor is a positive finite number.")
        new_zoom = min(max(self._zoom * factor, MIN_ZOOM), MAX_ZOOM)
        world = self.screen_to_world(screen[0], screen[1])
        half_x = self.width() / 2.0
        half_y = self.height() / 2.0
        self._zoom = new_zoom
        self._center = (
            world[0] - (screen[0] - half_x) / new_zoom,
            world[1] - (screen[1] - half_y) / new_zoom,
        )
        self.update()
        self.view_changed.emit()

    def pan_by(self, dx: float, dy: float) -> None:
        """Pan by a screen-space delta in pixels."""
        self._center = (
            self._center[0] - dx / self._zoom,
            self._center[1] - dy / self._zoom,
        )
        self.update()
        self.view_changed.emit()

    def home_view(self) -> None:
        """Fit the whole content bounding box into the widget."""
        bounds = self.content_bbox()
        if bounds is None:
            self._zoom = 1.0
            self._center = (0.0, 0.0)
        else:
            (min_x, min_y), (max_x, max_y) = bounds
            span_x = max(max_x - min_x, 1e-6)
            span_y = max(max_y - min_y, 1e-6)
            margin = 24.0
            zoom_x = (self.width() - 2 * margin) / span_x
            zoom_y = (self.height() - 2 * margin) / span_y
            self._zoom = min(max(min(zoom_x, zoom_y), MIN_ZOOM), MAX_ZOOM)
            self._center = ((min_x + max_x) / 2.0, (min_y + max_y) / 2.0)
        self.update()
        self.view_changed.emit()

    def content_bbox(self) -> tuple[Point, Point] | None:
        """The world bounding box of cells and the selected join overlay."""
        load = self._load
        points: list[Point] = []
        if load is not None:
            for cell in load.cells:
                points.append((cell.origin_x, cell.origin_y))
                points.append((cell.origin_x + cell.width, cell.origin_y + cell.height))
        sketch = self._sketch
        if load is not None and sketch is not None:
            anchor = load.cell(sketch.anchor_label)
            for point in (
                *sketch.anchor_polygon,
                *sketch.moved_polygon,
                *sketch.anchor_edge,
                *sketch.moved_edge,
            ):
                points.append((anchor.origin_x + point[0], anchor.origin_y + point[1]))
        page = self._page
        if page is not None:
            points.append((0.0, 0.0))
            points.append((page.max_width_mm, page.max_height_mm))
            for placement in page.placements:
                points.extend(placement.polygon)
        if not points:
            return None
        return (
            (min(p[0] for p in points), min(p[1] for p in points)),
            (max(p[0] for p in points), max(p[1] for p in points)),
        )

    def scale_bar(self) -> tuple[float, str] | None:
        """The scale-bar length in world units and its label, or ``None``."""
        load = self._load
        if load is None:
            return None
        target_world = SCALE_BAR_TARGET_PX / self._zoom
        length = nice_scale_length(target_world)
        return (length, _scale_bar_text(length, load.unit))

    def scale_bar_text(self) -> str:
        """The scale-bar label, or an empty string with no pool loaded."""
        bar = self.scale_bar()
        return "" if bar is None else bar[1]

    def world_to_screen(self, point: Point) -> QPointF:
        """Map a world point to widget pixels."""
        return QPointF(
            (point[0] - self._center[0]) * self._zoom + self.width() / 2.0,
            (point[1] - self._center[1]) * self._zoom + self.height() / 2.0,
        )

    def screen_to_world(self, x: float, y: float) -> Point:
        """Map widget pixels to a world point."""
        return (
            (x - self.width() / 2.0) / self._zoom + self._center[0],
            (y - self.height() / 2.0) / self._zoom + self._center[1],
        )

    # ---- events ----

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return
        factor = ZOOM_STEP ** (delta / 120.0)
        position = event.position()
        self.zoom_at((position.x(), position.y()), factor)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._begin_placement_drag(event.position()):
                event.accept()
                return
            if self._add_vertex_at(event.position()):
                event.accept()
                return
            self._drag_origin = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._placement_drag is not None:
            position = event.position()
            world = self.screen_to_world(position.x(), position.y())
            press = self._placement_press
            self._placement_delta = (world[0] - press[0], world[1] - press[1])
            self.update()
            event.accept()
            return
        origin = self._drag_origin
        if origin is not None:
            position = event.position()
            self.pan_by(position.x() - origin.x(), position.y() - origin.y())
            self._drag_origin = position
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._placement_drag is not None
        ):
            fragment_id = self._placement_drag
            delta = self._placement_delta
            self._placement_drag = None
            self._placement_delta = (0.0, 0.0)
            self.unsetCursor()
            self.update()
            if delta[0] != 0.0 or delta[1] != 0.0:
                self.placement_moved.emit(fragment_id, delta[0], delta[1])
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._drag_origin is not None
        ):
            self._drag_origin = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._draw_lines:
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.home_view()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_by(ZOOM_STEP)
            event.accept()
        elif key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
            self.zoom_by(1.0 / ZOOM_STEP)
            event.accept()
        elif key in (Qt.Key.Key_0, Qt.Key.Key_H):
            self.home_view()
            event.accept()
        elif self._draw_lines and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.commit_stroke()
            event.accept()
        elif self._draw_lines and key == Qt.Key.Key_Escape:
            self._stroke_label = None
            self._stroke = []
            self.update()
            event.accept()
        else:
            super().keyPressEvent(event)

    # ---- painting ----

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        colors = theme.current_palette()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(colors.background))
        load = self._load
        page = self._page
        if load is None and page is None:
            painter.setPen(QPen(QColor(colors.muted_foreground), 1))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Add fragments, then rank joins.",
            )
            painter.end()
            return
        painter.save()
        painter.setTransform(self._world_transform())
        if load is not None:
            self._paint_fragments(painter, load, colors)
            self._paint_outlines(painter, load, colors)
            self._paint_joins(painter, load, colors)
            self._paint_drawn_lines(painter, load, colors)
        self._paint_assemblies(painter, colors)
        painter.restore()
        if load is not None:
            self._paint_scale_bar(painter, colors)
        painter.end()

    def _world_transform(self) -> QTransform:
        transform = QTransform()
        transform.translate(self.width() / 2.0, self.height() / 2.0)
        transform.scale(self._zoom, self._zoom)
        transform.translate(-self._center[0], -self._center[1])
        return transform

    def _paint_fragments(
        self, painter: QPainter, load: WorkbenchLoad, colors: Palette
    ) -> None:
        layer = self._layers["fragments"]
        if not layer.visible:
            return
        painter.setOpacity(layer.opacity)
        for raster in load.rasters:
            image = self._image_for(raster.label, layer.contrast)
            cell = load.cell(raster.label)
            painter.save()
            painter.translate(cell.origin_x, cell.origin_y)
            self._apply_pixel_calibration(painter, load, raster.label)
            painter.drawImage(QPointF(0.0, 0.0), image)
            painter.restore()
        painter.setOpacity(1.0)

    def _paint_outlines(
        self, painter: QPainter, load: WorkbenchLoad, colors: Palette
    ) -> None:
        layer = self._layers["outlines"]
        session = self._session
        if not layer.visible or session is None:
            return
        width = 1.0 + 2.0 * layer.contrast
        painter.setOpacity(layer.opacity)
        painter.setPen(QPen(QColor(colors.anchor), width))
        for fragment in session.fragments():
            cell = load.cell(fragment.label)
            polygon = QPolygonF(
                [
                    QPointF(cell.origin_x + x, cell.origin_y + y)
                    for x, y in fragment.polygon
                ]
            )
            painter.setBrush(QColor(colors.anchor + "33"))
            painter.drawPolygon(polygon)
        painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        painter.setPen(QPen(QColor(colors.muted_foreground), 1))
        for fragment in session.fragments():
            cell = load.cell(fragment.label)
            painter.drawText(
                QPointF(cell.origin_x, cell.origin_y - 2.0), fragment.label
            )
        painter.setOpacity(1.0)

    def _paint_joins(
        self, painter: QPainter, load: WorkbenchLoad, colors: Palette
    ) -> None:
        layer = self._layers["joins"]
        sketch = self._sketch
        pose = self._pose
        if not layer.visible or sketch is None or pose is None:
            return
        anchor_cell = load.cell(sketch.anchor_label)
        width = 1.5 + 2.5 * layer.contrast
        painter.setOpacity(layer.opacity)
        image = self._image_for(sketch.moved_label, 1.0)
        painter.save()
        painter.translate(anchor_cell.origin_x, anchor_cell.origin_y)
        painter.translate(pose.translation_x, pose.translation_y)
        painter.rotate(math.degrees(pose.rotation_radians))
        self._apply_pixel_calibration(painter, load, sketch.moved_label)
        painter.drawImage(QPointF(0.0, 0.0), image)
        painter.restore()
        moved_polygon = QPolygonF(
            [
                QPointF(anchor_cell.origin_x + x, anchor_cell.origin_y + y)
                for x, y in sketch.moved_polygon
            ]
        )
        painter.setPen(QPen(QColor(colors.accent), width))
        painter.setBrush(QColor(colors.accent + "33"))
        painter.drawPolygon(moved_polygon)
        painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        for edge in (sketch.anchor_edge, sketch.moved_edge):
            polyline = QPolygonF(
                [
                    QPointF(anchor_cell.origin_x + x, anchor_cell.origin_y + y)
                    for x, y in edge
                ]
            )
            painter.setPen(QPen(QColor(colors.accent), width + 1.0))
            painter.drawPolyline(polyline)
        painter.setOpacity(1.0)

    def _paint_assemblies(self, painter: QPainter, colors: Palette) -> None:
        layer = self._layers["assemblies"]
        page = self._page
        if not layer.visible or page is None:
            return
        width = 1.0 + 2.0 * layer.contrast
        painter.setOpacity(layer.opacity)
        painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        outer = QPen(QColor(colors.muted_foreground), width)
        outer.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(outer)
        painter.drawRect(QRectF(0.0, 0.0, page.max_width_mm, page.max_height_mm))
        painter.setPen(QPen(QColor(colors.border), width))
        painter.drawRect(QRectF(0.0, 0.0, page.min_width_mm, page.min_height_mm))
        painter.setPen(QPen(QColor(colors.accent), width))
        painter.setBrush(QColor(colors.accent + "33"))
        for placement in page.placements:
            polygon = QPolygonF(
                [
                    QPointF(x_coord, y_coord)
                    for x_coord, y_coord in self._painted_polygon(placement)
                ]
            )
            painter.drawPolygon(polygon)
            painted = self._painted_polygon(placement)
            count = len(painted)
            centroid_x = sum(point[0] for point in painted) / count
            centroid_y = sum(point[1] for point in painted) / count
            painter.drawText(QPointF(centroid_x, centroid_y), placement.label)
        painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        painter.setPen(QPen(QColor(colors.foreground), 1))
        painter.drawText(QPointF(0.0, -2.0), "page_global_mm · hypothesis")
        painter.setOpacity(1.0)

    def _paint_drawn_lines(
        self, painter: QPainter, load: WorkbenchLoad, colors: Palette
    ) -> None:
        painter.setPen(QPen(QColor(colors.accent), 1.5))
        painter.setBrush(QColor(colors.accent + "22"))
        for line in self._drawn:
            cell = load.cell(line.label)
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(cell.origin_x + x_coord, cell.origin_y + y_coord)
                        for x_coord, y_coord in line.region_mm
                    ]
                )
            )
            painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            painter.drawPolyline(
                QPolygonF(
                    [
                        QPointF(cell.origin_x + x_coord, cell.origin_y + y_coord)
                        for x_coord, y_coord in line.baseline_mm
                    ]
                )
            )
        if self._stroke_label is None or not self._stroke:
            painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            return
        cell = load.cell(self._stroke_label)
        painter.setPen(QPen(QColor(colors.foreground), 1.5))
        painter.drawPolyline(
            QPolygonF(
                [
                    QPointF(cell.origin_x + x_coord, cell.origin_y + y_coord)
                    for x_coord, y_coord in self._stroke
                ]
            )
        )
        painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))

    def _add_vertex_at(self, position: QPointF) -> bool:
        """Add one millimetre vertex. False means the click may pan."""
        if not self._draw_lines:
            return False
        load = self._load
        if load is None:
            self.draw_notice.emit(NO_POOL)
            return True
        if load.frame != "fragment_local_mm" or load.pixels_per_mm is None:
            self.draw_notice.emit(NEEDS_MEASURED_SCALE)
            return True
        world = self.screen_to_world(position.x(), position.y())
        label = self._cell_at(world)
        if label is None:
            return False
        if self._stroke_label not in (None, label):
            return True
        cell = load.cell(label)
        self._stroke_label = label
        self._stroke.append((world[0] - cell.origin_x, world[1] - cell.origin_y))
        self._drag_origin = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()
        return True

    def _cell_at(self, world: Point) -> str | None:
        load = self._load
        if load is None:
            return None
        polygons: dict[str, tuple[Point, ...]] = {}
        if self._session is not None:
            polygons = {item.label: item.polygon for item in self._session.fragments()}
        for cell in load.cells:
            local = (world[0] - cell.origin_x, world[1] - cell.origin_y)
            polygon = polygons.get(cell.label)
            if polygon is not None:
                if _point_in_polygon(local, polygon):
                    return cell.label
                continue
            if (
                cell.origin_x <= world[0] <= cell.origin_x + cell.width
                and cell.origin_y <= world[1] <= cell.origin_y + cell.height
            ):
                return cell.label
        return None

    def _begin_placement_drag(self, position: QPointF) -> bool:
        if not self._edit_placements or not self._layers["assemblies"].visible:
            return False
        page = self._page
        if page is None:
            return False
        world = self.screen_to_world(position.x(), position.y())
        hit = placement_at(page.placements, world)
        if hit is None:
            return False
        self._drag_origin = None
        self._placement_drag = hit.fragment_id
        self._placement_press = world
        self._placement_delta = (0.0, 0.0)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        return True

    def _painted_polygon(self, placement: PagePlacement) -> tuple[Point, ...]:
        if self._placement_drag != placement.fragment_id:
            return placement.polygon
        delta_x, delta_y = self._placement_delta
        return tuple(
            (point[0] + delta_x, point[1] + delta_y) for point in placement.polygon
        )

    def _apply_pixel_calibration(
        self, painter: QPainter, load: WorkbenchLoad, label: str
    ) -> None:
        """Map a fragment's pixels into its rank frame when calibrated.

        In ``source_pixels`` a pixel index is already a rank point. In
        ``fragment_local_mm`` the rank point is ``(p + 0.5) / pixels_per_mm
        + translation`` with the translation from the pixel outline's
        centroid, so the painter scales by ``1 / pixels_per_mm`` and
        translates by the centroid offset.
        """
        if load.frame != "fragment_local_mm":
            return
        pixels_per_mm = load.pixels_per_mm
        if pixels_per_mm is None:
            raise ValueError("A millimetre canvas has a measured scale.")
        translation = pixel_to_rank_translation(
            load.pixel_outline(label).polygon, pixels_per_mm
        )
        painter.scale(1.0 / pixels_per_mm, 1.0 / pixels_per_mm)
        painter.translate(
            0.5 / pixels_per_mm + translation[0],
            0.5 / pixels_per_mm + translation[1],
        )

    def _image_for(self, label: str, contrast: float) -> QImage:
        """The fragment image, contrast-stretched around mid grey."""
        if contrast >= 1.0:
            return self._images[label]
        bucket = round(contrast * 20)
        cached = self._contrast_cache.get((label, bucket))
        if cached is not None:
            return cached
        load = self._load
        if load is None:
            raise ValueError("No pool is loaded.")
        raster = load.raster(label)
        gain = 0.5 + 1.5 * contrast
        table = bytes(
            min(255, max(0, round((value - 128) * gain + 128))) for value in range(256)
        )
        stretched = raster.samples.translate(table)
        image = _gray_image(stretched, raster.width, raster.height)
        self._contrast_cache[(label, bucket)] = image
        return image

    def _paint_scale_bar(self, painter: QPainter, colors: Palette) -> None:
        bar = self.scale_bar()
        if bar is None:
            return
        length, text = bar
        screen_length = length * self._zoom
        margin = 12.0
        card_height = 26.0
        card_y = self.height() - margin - card_height
        metrics = painter.fontMetrics()
        text_width = metrics.horizontalAdvance(text)
        card_width = 16.0 + screen_length + 8.0 + text_width
        rect = QRectF(margin, card_y, max(card_width, 48.0), card_height)
        painter.setPen(QPen(QColor(colors.border), 1))
        painter.setBrush(QColor(colors.card))
        painter.drawRect(rect)
        line_y = card_y + card_height - 9.0
        x0 = margin + 8.0
        painter.setPen(QPen(QColor(colors.foreground), 2))
        painter.drawLine(QPointF(x0, line_y), QPointF(x0 + screen_length, line_y))
        painter.setPen(QPen(QColor(colors.foreground), 1))
        painter.drawLine(QPointF(x0, line_y - 3), QPointF(x0, line_y + 3))
        painter.drawLine(
            QPointF(x0 + screen_length, line_y - 3),
            QPointF(x0 + screen_length, line_y + 3),
        )
        painter.drawText(QPointF(x0 + screen_length + 6.0, line_y + 4.0), text)


def _gray_image(samples: bytes, width: int, height: int) -> QImage:
    """Copy 8-bit grayscale samples into a QImage."""
    return QImage(samples, width, height, width, QImage.Format.Format_Grayscale8).copy()
