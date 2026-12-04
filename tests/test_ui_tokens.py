"""Design-token and theme tests. The parent process does not import Qt.

The offscreen window check at the bottom runs in a subprocess, like
``tests/test_review_window.py``, so importing ``prw.ui`` here stays
Qt-free: ``prw.ui.tokens``, ``prw.ui.stylesheet``, and ``prw.ui.registry``
declare the whole look without a display.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from prw.ui import block_names
from prw.ui.registry import REGISTRY
from prw.ui.stylesheet import DEFAULT_FONTS, build_stylesheet
from prw.ui.tokens import (
    FONT_BODY,
    FONT_HEADING,
    FONT_MONO,
    GENERIC_FONT_FAMILIES,
    MODES,
    PALETTES,
    RADIUS,
    SPACE,
    TYPE_SCALE,
    contrast_ratio,
    palette,
    parse_font_stack,
)

_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")

# Pairs that carry text (WCAG 2.x AA needs 4.5:1 for normal text).
_TEXT_PAIRS = (
    ("foreground", "background"),
    ("foreground", "card"),
    ("foreground", "muted"),
    ("foreground", "accent_soft"),
    ("foreground", "paper"),
    ("muted_foreground", "background"),
    ("muted_foreground", "card"),
    ("muted_foreground", "muted"),
    ("muted_foreground", "paper"),
    ("on_primary", "primary"),
    ("on_accent", "accent"),
    ("on_danger", "danger"),
)

# Borders and sketch lines are non-text UI: WCAG 1.4.11 asks 3:1.
_GRAPHIC_PAIRS = (
    ("border", "card"),
    ("border", "background"),
    ("anchor", "paper"),
    ("moved", "paper"),
    ("primary", "card"),
    ("ring", "background"),
)


def test_every_mode_keeps_text_contrast_at_4_5_or_better() -> None:
    for mode in MODES:
        colors = palette(mode)
        for foreground, background in _TEXT_PAIRS:
            ratio = contrast_ratio(
                getattr(colors, foreground), getattr(colors, background)
            )
            assert ratio >= 4.5, f"{mode}: {foreground} on {background} is {ratio:.2f}"


def test_every_mode_keeps_graphic_contrast_at_3_or_better() -> None:
    for mode in MODES:
        colors = palette(mode)
        for foreground, background in _GRAPHIC_PAIRS:
            ratio = contrast_ratio(
                getattr(colors, foreground), getattr(colors, background)
            )
            assert ratio >= 3.0, f"{mode}: {foreground} on {background} is {ratio:.2f}"


def test_spacing_scale_is_a_4pt_rhythm() -> None:
    assert len(SPACE) >= 4
    assert all(step % 4 == 0 for step in SPACE)
    assert list(SPACE) == sorted(SPACE)
    assert min(RADIUS.values()) >= 4
    sizes = {role: size for role, size, _weight in TYPE_SCALE}
    assert sizes["body"] >= 13
    assert min(sizes.values()) >= 12


def test_stylesheet_uses_only_token_colors_in_every_mode() -> None:
    for mode in MODES:
        sheet = build_stylesheet(mode)
        colors = palette(mode)
        stray = {
            found
            for found in _HEX.findall(sheet)
            if found.lower() not in colors.hexes()
        }
        assert not stray, f"{mode} stylesheet has stray hex values: {stray}"
        for needed in (
            'QPushButton[variant="primary"]',
            'QPushButton[variant="danger"]',
            'QPushButton[variant="ghost"]',
            'QWidget[panel="card"]',
            'QLabel[kind="banner"]',
            "QListWidget::item:selected",
            "QLineEdit:focus",
            "QPushButton:focus",
        ):
            assert needed in sheet, f"{mode} stylesheet lacks {needed}"


def test_unknown_theme_mode_is_refused() -> None:
    for bad in ("", "blue", "LIGHT"):
        try:
            build_stylesheet(bad)
        except ValueError:
            continue
        raise AssertionError(f"mode {bad!r} should raise ValueError")


def test_registry_entries_point_at_real_blocks() -> None:
    names = block_names()
    assert len(names) == len(set(names))
    assert len(names) == len(REGISTRY)
    for block in REGISTRY:
        module_path = Path(*block.module.split(".")).with_suffix(".py")
        assert (Path("src") / module_path).exists(), block.module
        assert block.name in module_path.name or block.module.endswith("components")
        assert block.tokens, block.name


_DRIVER = """
import json
import os
import sys

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from prw.review_qt import ReviewWindow
from prw.ui import theme
from prw.ui.tokens import DARK, LIGHT


def main() -> int:
    app = QApplication(["prw-ui-theme-test"])
    window = ReviewWindow(theme_mode="dark")
    window.show()
    sheet = app.styleSheet()
    pixmap = window.centralWidget().grab()
    report = {
        "mode": theme.current_mode(),
        "has_dark_background": DARK.background in sheet,
        "has_light_background": LIGHT.background in sheet,
        "has_primary_button_rule": 'QPushButton[variant="primary"]' in sheet,
        "pixmap_width": pixmap.width(),
        "pixmap_height": pixmap.height(),
        "fonts": theme.resolved_font_stacks(),
        "installed": sorted(QFontDatabase.families()),
    }
    print(json.dumps(report), flush=True)
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
"""


def test_review_window_applies_the_dark_theme_offscreen(tmp_path: Path) -> None:
    driver = tmp_path / "drive_theme.py"
    driver.write_text(_DRIVER, encoding="utf-8")
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, str(driver)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["mode"] == "dark"
    assert report["has_dark_background"] is True
    assert report["has_light_background"] is False
    assert report["has_primary_button_rule"] is True
    assert report["pixmap_width"] > 0
    assert report["pixmap_height"] > 0
    installed = set(report["installed"])
    assert set(report["fonts"]) == set(DEFAULT_FONTS)
    for role, stack in report["fonts"].items():
        # A resolved stack is all concrete families: no generic alias is
        # ever emitted, because on some platforms the alias itself is the
        # missing family that triggers the qt.qpa.fonts warning.
        families = tuple(part.strip().strip('"') for part in stack.split(","))
        assert families, role
        assert not any(name.lower() in GENERIC_FONT_FAMILIES for name in families)
        for family in families:
            assert family in installed, f"{role}: {family!r} is not installed"


def test_parse_font_stack_splits_concrete_families_and_generic() -> None:
    families, generic = parse_font_stack(FONT_BODY)
    assert families == (
        "SF Pro Text",
        "Segoe UI",
        "Inter",
        "Helvetica Neue",
        "Arial",
    )
    assert generic == "sans-serif"
    assert generic in GENERIC_FONT_FAMILIES
    families, generic = parse_font_stack(FONT_HEADING)
    assert families == ("Iowan Old Style", "Georgia", "Times New Roman")
    assert generic == "serif"
    families, generic = parse_font_stack(FONT_MONO)
    assert families == ("SF Mono", "Cascadia Code", "Consolas", "DejaVu Sans Mono")
    assert generic == "monospace"
    for bad in ("Georgia", '"Georgia", Arial', ""):
        with pytest.raises(ValueError, match="generic"):
            parse_font_stack(bad)


def test_build_stylesheet_accepts_per_role_font_overrides() -> None:
    sheet = build_stylesheet("light")
    assert FONT_BODY in sheet
    overridden = build_stylesheet("dark", fonts={"body": '"Test Face", "Other Face"'})
    assert '"Test Face", "Other Face"' in overridden
    assert FONT_BODY not in overridden
    assert FONT_HEADING in overridden
    assert FONT_MONO in overridden
    colors = palette("dark")
    stray = {
        found
        for found in _HEX.findall(overridden)
        if found.lower() not in colors.hexes()
    }
    assert not stray


def test_palettes_cover_both_modes() -> None:
    assert set(PALETTES) == set(MODES)
    assert palette("light").name == "light"
    assert palette("dark").name == "dark"
