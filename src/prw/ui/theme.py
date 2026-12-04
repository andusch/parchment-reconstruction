"""Central theme service for the Qt shell.

Theme switching lives here and only here (ui-ux-pro-max stack guidance:
one theme service sets the application stylesheet; no widget sets its own
colors). ``apply_theme`` is idempotent, so the review window can call it
with its configured mode even when a caller already applied one.
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from prw.ui.stylesheet import build_stylesheet
from prw.ui.tokens import (
    DEFAULT_MODE,
    MODES,
    Palette,
    palette,
)

_current_mode: str = DEFAULT_MODE


def apply_theme(app: QApplication, mode: str = DEFAULT_MODE) -> None:
    """Apply ``mode`` ("light" or "dark") to the whole application."""
    colors = palette(mode)  # raises ValueError on an unknown mode
    global _current_mode
    _current_mode = colors.name
    app.setStyleSheet(build_stylesheet(colors.name))
    qt_palette = app.palette()
    qt_palette.setColor(QPalette.ColorRole.Window, QColor(colors.background))
    qt_palette.setColor(QPalette.ColorRole.WindowText, QColor(colors.foreground))
    qt_palette.setColor(QPalette.ColorRole.Base, QColor(colors.card))
    qt_palette.setColor(QPalette.ColorRole.Text, QColor(colors.foreground))
    qt_palette.setColor(QPalette.ColorRole.Button, QColor(colors.muted))
    qt_palette.setColor(QPalette.ColorRole.ButtonText, QColor(colors.foreground))
    qt_palette.setColor(QPalette.ColorRole.Highlight, QColor(colors.primary))
    qt_palette.setColor(QPalette.ColorRole.HighlightedText, QColor(colors.on_primary))
    qt_palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(colors.card))
    qt_palette.setColor(QPalette.ColorRole.ToolTipText, QColor(colors.foreground))
    app.setPalette(qt_palette)


def current_mode() -> str:
    """The mode most recently applied, or the default before any apply."""
    return _current_mode


def current_palette() -> Palette:
    """The palette of the current mode, for custom-painted widgets."""
    return palette(_current_mode)


def modes() -> tuple[str, ...]:
    """The valid ``--theme`` choices."""
    return MODES
