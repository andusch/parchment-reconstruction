"""Build the Qt stylesheet from the design tokens. No Qt import here.

The builder is the only place that turns tokens into QSS, so a hex value
can appear in a rendered widget only if it is declared in
``prw.ui.tokens``. ``tests/test_ui_tokens.py`` scans the output and fails
on any stray ``#rrggbb``.
"""

from __future__ import annotations

from collections.abc import Mapping

from prw.ui.tokens import (
    FONT_BODY,
    FONT_HEADING,
    FONT_MONO,
    RADIUS,
    TARGET_MIN_HEIGHT,
    TYPE_SCALE,
    palette,
)

_ROLES = {role: (size, weight) for role, size, weight in TYPE_SCALE}

# The declared font stacks, by role. ``fonts`` overrides them per role, so
# the theme service can substitute machine-resolved stacks without this
# module importing Qt.
DEFAULT_FONTS: Mapping[str, str] = {
    "heading": FONT_HEADING,
    "body": FONT_BODY,
    "mono": FONT_MONO,
}


def build_stylesheet(mode: str, fonts: Mapping[str, str] | None = None) -> str:
    """Return the application-wide QSS for ``mode`` ("light" or "dark").

    ``fonts`` optionally overrides the font stack of a role ("heading",
    "body", "mono"), for example with stacks already filtered to families
    installed on this machine.
    """
    colors = palette(mode)
    stacks = {**DEFAULT_FONTS, **(fonts or {})}
    body_size, body_weight = _ROLES["body"]
    caption_size, caption_weight = _ROLES["caption"]
    label_size, label_weight = _ROLES["label"]
    title_size, title_weight = _ROLES["title"]
    heading_size, heading_weight = _ROLES["heading"]
    return f"""
QMainWindow, QDialog {{
    background: {colors.background};
}}
QWidget {{
    background: transparent;
    color: {colors.foreground};
    font-family: {stacks["body"]};
    font-size: {body_size}px;
    font-weight: {body_weight};
}}
QLabel {{
    background: transparent;
    color: {colors.foreground};
}}
QLabel[role="section"] {{
    color: {colors.muted_foreground};
    font-size: {label_size}px;
    font-weight: {label_weight};
}}
QLabel[role="meta"] {{
    color: {colors.muted_foreground};
    font-size: {caption_size}px;
    font-weight: {caption_weight};
}}
QLabel#listHeading {{
    color: {colors.foreground};
    font-family: {stacks["heading"]};
    font-size: {title_size}px;
    font-weight: {title_weight};
}}
QLabel[role="heading"] {{
    color: {colors.foreground};
    font-family: {stacks["heading"]};
    font-size: {heading_size}px;
    font-weight: {heading_weight};
}}
QLabel#status {{
    color: {colors.muted_foreground};
    font-size: {caption_size}px;
}}
QLabel[kind="banner"] {{
    background: {colors.accent_soft};
    border: 1px solid {colors.border};
    border-left: 4px solid {colors.accent};
    border-radius: {RADIUS["lg"]}px;
    color: {colors.foreground};
    padding: 10px 12px;
}}
QLabel[kind="note"] {{
    background: {colors.muted};
    border: 1px solid {colors.border};
    border-radius: {RADIUS["lg"]}px;
    color: {colors.foreground};
    padding: 8px 12px;
}}
QWidget[panel="card"] {{
    background: {colors.card};
    border: 1px solid {colors.border};
    border-radius: {RADIUS["xl"]}px;
}}
QPushButton {{
    background: {colors.muted};
    border: 1px solid {colors.border};
    border-radius: {RADIUS["md"]}px;
    color: {colors.foreground};
    min-height: {TARGET_MIN_HEIGHT}px;
    padding: 6px 12px;
}}
QPushButton:hover {{
    border: 1px solid {colors.ring};
}}
QPushButton:pressed {{
    background: {colors.border};
}}
QPushButton:focus {{
    border: 2px solid {colors.ring};
}}
QPushButton:disabled {{
    background: {colors.muted};
    border: 1px solid {colors.border};
    color: {colors.muted_foreground};
}}
QPushButton[variant="primary"] {{
    background: {colors.primary};
    border: 1px solid {colors.primary};
    color: {colors.on_primary};
    font-weight: 600;
}}
QPushButton[variant="primary"]:hover {{
    border: 1px solid {colors.ring};
}}
QPushButton[variant="primary"]:pressed {{
    background: {colors.ring};
}}
QPushButton[variant="danger"] {{
    background: {colors.danger};
    border: 1px solid {colors.danger};
    color: {colors.on_danger};
}}
QPushButton[variant="ghost"] {{
    background: transparent;
    border: 1px solid {colors.border};
    color: {colors.foreground};
}}
QLineEdit {{
    background: {colors.background};
    border: 1px solid {colors.border};
    border-radius: {RADIUS["md"]}px;
    color: {colors.foreground};
    min-height: {TARGET_MIN_HEIGHT}px;
    padding: 4px 8px;
    selection-background-color: {colors.primary};
    selection-color: {colors.on_primary};
}}
QLineEdit:focus {{
    border: 2px solid {colors.ring};
}}
QLineEdit:disabled {{
    background: {colors.muted};
    color: {colors.muted_foreground};
}}
QListWidget {{
    background: {colors.background};
    border: 1px solid {colors.border};
    border-radius: {RADIUS["lg"]}px;
    color: {colors.foreground};
    outline: none;
    padding: 4px;
}}
QListWidget:focus {{
    border: 2px solid {colors.ring};
}}
QListWidget::item {{
    border-radius: {RADIUS["sm"]}px;
    min-height: {TARGET_MIN_HEIGHT - 6}px;
    padding: 5px 8px;
}}
QListWidget::item:hover {{
    background: {colors.muted};
}}
QListWidget::item:selected {{
    background: {colors.primary};
    color: {colors.on_primary};
}}
QListWidget#hypotheses {{
    font-family: {stacks["mono"]};
    font-size: {caption_size}px;
}}
QListWidget#hypotheses::item:selected {{
    background: {colors.primary};
    color: {colors.on_primary};
}}
QToolTip {{
    background: {colors.card};
    border: 1px solid {colors.border};
    color: {colors.foreground};
    padding: 4px 8px;
}}
QMenuBar {{
    background: {colors.background};
    color: {colors.foreground};
}}
QMenuBar::item {{
    padding: 4px 10px;
}}
QMenuBar::item:selected {{
    background: {colors.muted};
}}
QMenu {{
    background: {colors.card};
    border: 1px solid {colors.border};
    color: {colors.foreground};
}}
QMenu::item {{
    padding: 5px 12px;
    min-height: 24px;
}}
QMenu::item:selected {{
    background: {colors.muted};
}}
QMenu::item:checked {{
    background: {colors.accent_soft};
}}
QStatusBar {{
    background: {colors.muted};
    border-top: 1px solid {colors.border};
    color: {colors.muted_foreground};
    font-size: {caption_size}px;
}}
QStatusBar::item {{
    border: none;
}}
QStatusBar QLabel {{
    color: {colors.muted_foreground};
}}
QDockWidget {{
    background: {colors.card};
    border: 1px solid {colors.border};
    color: {colors.foreground};
}}
QDockWidget::title {{
    background: {colors.muted};
    border-bottom: 1px solid {colors.border};
    color: {colors.foreground};
    font-size: {title_size}px;
    font-weight: {title_weight};
    padding: 6px 10px;
}}
QWidget#fragmentCanvas {{
    background: {colors.background};
    border: 1px solid {colors.border};
    border-radius: {RADIUS["lg"]}px;
}}
QCheckBox {{
    color: {colors.foreground};
    min-height: 24px;
    spacing: 8px;
}}
QCheckBox::indicator {{
    background: {colors.background};
    border: 1px solid {colors.border};
    border-radius: {RADIUS["sm"]}px;
    height: 16px;
    width: 16px;
}}
QCheckBox::indicator:checked {{
    background: {colors.primary};
    border: 1px solid {colors.primary};
}}
QCheckBox::indicator:focus {{
    border: 2px solid {colors.ring};
}}
QSlider {{
    min-height: 24px;
}}
QSlider::groove:horizontal {{
    background: {colors.muted};
    border: 1px solid {colors.border};
    border-radius: 2px;
    height: 4px;
}}
QSlider::handle:horizontal {{
    background: {colors.primary};
    border: 1px solid {colors.ring};
    border-radius: 6px;
    height: 12px;
    margin: -5px 0;
    width: 12px;
}}
QSlider::handle:horizontal:focus {{
    border: 2px solid {colors.ring};
}}
QSlider::sub-page:horizontal {{
    background: {colors.primary};
    border-radius: 2px;
}}
"""
