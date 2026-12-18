"""Central theme service for the Qt shell.

Theme switching lives here and only here (ui-ux-pro-max stack guidance:
one theme service sets the application stylesheet; no widget sets its own
colors). ``apply_theme`` is idempotent, so the review window can call it
with its configured mode even when a caller already applied one.

The declared font stacks in ``prw.ui.tokens`` are preference lists for
macOS, Windows, and Linux. Qt logs a ``qt.qpa.fonts`` warning when a
stylesheet requests a family this machine does not have, so
``resolved_font_stacks`` filters each stack to the families
``QFontDatabase`` actually reports, appending the platform system font as
a concrete fallback. The theme service is the only place that asks Qt
which families exist.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtGui import QColor, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication

from prw.ui.stylesheet import DEFAULT_FONTS, build_stylesheet
from prw.ui.tokens import (
    DEFAULT_MODE,
    MODES,
    Palette,
    palette,
    parse_font_stack,
)

_current_mode: str = DEFAULT_MODE
_resolved_fonts: dict[str, str] | None = None


def resolved_font_stacks() -> dict[str, str]:
    """The token font stacks filtered to families installed on this machine.

    Each role's stack keeps the token's preference order and ends in a
    concrete installed family (the platform system font's first installed
    family for that role), so the stylesheet never requests a family Qt
    would report missing. Generic aliases such as ``sans-serif`` are never
    emitted: on some platforms the alias itself is the missing family that
    triggers the ``qt.qpa.fonts`` warning. Requires a ``QApplication`` to
    exist; the result is cached for the process.
    """
    global _resolved_fonts
    if _resolved_fonts is None:
        installed = frozenset(QFontDatabase.families())
        if not installed:
            installed = _windows_fonts_when_the_database_is_empty()
        if not installed:
            raise ValueError("No font family is installed on this machine.")
        resolved: dict[str, str] = {}
        for role, stack in DEFAULT_FONTS.items():
            families, _generic = parse_font_stack(stack)
            kept = [name for name in families if name in installed]
            fallback = _system_fallback(role, installed)
            if fallback not in kept:
                kept.append(fallback)
            resolved[role] = ", ".join(f'"{name}"' for name in kept)
        _resolved_fonts = resolved
    return dict(_resolved_fonts)


def _windows_fonts_when_the_database_is_empty() -> frozenset[str]:
    """Load the Windows UI fonts when the offscreen plugin reports none.

    The Windows offscreen platform does not enumerate ``C:\\Windows\\Fonts``.
    Registering those files makes the same families available that a
    desktop session would report. Other platforms leave the database alone.
    """
    if not sys.platform.startswith("win"):
        return frozenset()
    windir = os.environ.get("WINDIR", r"C:\Windows")
    fonts = Path(windir) / "Fonts"
    for name in ("segoeui.ttf", "arial.ttf", "georgia.ttf", "times.ttf", "consola.ttf"):
        path = fonts / name
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))
    return frozenset(QFontDatabase.families())


def _system_fallback(role: str, installed: frozenset[str]) -> str:
    """The first installed family of the platform system font for ``role``."""
    system = QFontDatabase.systemFont(
        QFontDatabase.SystemFont.FixedFont
        if role == "mono"
        else QFontDatabase.SystemFont.GeneralFont
    )
    for name in system.families():
        if name in installed:
            return name
    return sorted(installed)[0]


def apply_theme(app: QApplication, mode: str = DEFAULT_MODE) -> None:
    """Apply ``mode`` ("light" or "dark") to the whole application."""
    colors = palette(mode)  # raises ValueError on an unknown mode
    global _current_mode
    _current_mode = colors.name
    app.setStyleSheet(build_stylesheet(colors.name, resolved_font_stacks()))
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
