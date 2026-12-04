"""Design tokens for the Qt shell: the single source of truth for the look.

This module is the ``registry`` of the workbench UI in the sense of a
component registry such as 21st.dev: every color, spacing step, radius,
type size, and motion duration used by a widget is declared here once and
referenced by name. Widgets and the stylesheet builder never hard-code a
hex value. The module imports no Qt, so the headless console and the tests
can read the tokens without a display.

The palette follows the scholarly direction chosen with the ui-ux-pro-max
skill (academic navy + citation gold, data-dense dashboard layout, light and
dark mode paired). Every text/foreground pair below is asserted at 4.5:1 or
better in ``tests/test_ui_tokens.py``; borders are asserted at 3:1.

Fonts are system stacks, not bundled files: the workbench makes no network
call (AGENTS.md rule 5) and adds no runtime dependency (rule 9). The
intended pairing is a serif display face for headings and a highly legible
sans for body text (ui-ux-pro-max suggests Crimson Pro / Atkinson
Hyperlegible); the stacks below resolve to the closest installed system
equivalents on macOS, Windows, and Linux.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

type ThemeMode = str

MODES: tuple[ThemeMode, ...] = ("light", "dark")
DEFAULT_MODE: ThemeMode = "light"


@dataclass(frozen=True)
class Palette:
    """One theme's semantic colors. Names, not hex values, are the API."""

    name: ThemeMode
    background: str
    card: str
    foreground: str
    muted: str
    muted_foreground: str
    border: str
    primary: str
    on_primary: str
    accent: str
    on_accent: str
    accent_soft: str
    danger: str
    on_danger: str
    ring: str
    paper: str
    anchor: str
    moved: str

    def hexes(self) -> frozenset[str]:
        """Every hex value this palette owns, for the no-stray-hex test."""
        return frozenset(
            value.lower()
            for key, value in vars(self).items()
            if key != "name" and isinstance(value, str)
        )


LIGHT = Palette(
    name="light",
    background="#F8FAFC",
    card="#FFFFFF",
    foreground="#0F172A",
    muted="#E9EEF5",
    muted_foreground="#475569",
    border="#7E8FA3",
    primary="#1E3A5F",
    on_primary="#FFFFFF",
    accent="#B45309",
    on_accent="#FFFFFF",
    accent_soft="#FDF3E7",
    danger="#DC2626",
    on_danger="#FFFFFF",
    ring="#1E3A5F",
    paper="#F4F1EA",
    anchor="#1F4E79",
    moved="#8C2F39",
)

DARK = Palette(
    name="dark",
    background="#0B1220",
    card="#131F33",
    foreground="#E7EDF6",
    muted="#1C2A42",
    muted_foreground="#A3B3C9",
    border="#5A7396",
    primary="#8FB3E2",
    on_primary="#0B1220",
    accent="#D9A45B",
    on_accent="#241A08",
    accent_soft="#2A2118",
    danger="#F08A8A",
    on_danger="#2A0B0B",
    ring="#8FB3E2",
    paper="#1A2436",
    anchor="#9CC0EE",
    moved="#F0A3AB",
)

PALETTES: Mapping[ThemeMode, Palette] = {"light": LIGHT, "dark": DARK}


def palette(mode: str) -> Palette:
    """Return the palette for ``mode`` or raise ``ValueError``."""
    found = PALETTES.get(mode)
    if found is None:
        raise ValueError(f"theme mode is one of {MODES}, got {mode!r}.")
    return found


# 4/8pt spacing rhythm (ui-ux-pro-max spacing-scale). Index by name in the
# stylesheet builder; tests assert every step is a multiple of 4.
SPACE: tuple[int, ...] = (4, 8, 12, 16, 24, 32, 48)

RADIUS: Mapping[str, int] = {"sm": 4, "md": 6, "lg": 8, "xl": 12}

# Type scale: (role, size in px, weight). Body is 13px on desktop; the
# smallest text is 12px, never below the readable floor.
TYPE_SCALE: tuple[tuple[str, int, int], ...] = (
    ("caption", 12, 500),
    ("body", 13, 400),
    ("label", 12, 600),
    ("title", 16, 600),
    ("heading", 20, 700),
    ("display", 24, 700),
)
LINE_HEIGHT = 1.5

FONT_HEADING = '"Iowan Old Style", Georgia, "Times New Roman", serif'
FONT_BODY = '"SF Pro Text", "Segoe UI", Inter, "Helvetica Neue", Arial, sans-serif'
FONT_MONO = '"SF Mono", "Cascadia Code", Consolas, "DejaVu Sans Mono", monospace'

# Generic CSS/Qt family aliases are fallbacks, not concrete families. Qt
# warns at startup when a stylesheet requests a family this machine does
# not have, so ``prw.ui.theme`` filters the concrete families of each stack
# against ``QFontDatabase.families()`` before the stylesheet is built.
GENERIC_FONT_FAMILIES: frozenset[str] = frozenset(
    {
        "serif",
        "sans-serif",
        "monospace",
        "cursive",
        "fantasy",
        "system-ui",
        "ui-serif",
        "ui-sans-serif",
        "ui-monospace",
        "ui-rounded",
    }
)


def parse_font_stack(stack: str) -> tuple[tuple[str, ...], str]:
    """Split a token font stack into its concrete families and generic fallback.

    ``'"SF Pro Text", "Segoe UI", sans-serif'`` parses to
    ``(("SF Pro Text", "Segoe UI"), "sans-serif")``. Every declared stack
    ends in a generic family, so a stack without one is refused.
    """
    families: list[str] = []
    generic = ""
    for part in stack.split(","):
        name = part.strip().strip('"').strip("'").strip()
        if name == "":
            continue
        if name.lower() in GENERIC_FONT_FAMILIES:
            generic = name
        else:
            families.append(name)
    if generic == "":
        raise ValueError(f"A font stack ends in a generic family, got {stack!r}.")
    return tuple(families), generic


# Motion tokens. Qt stylesheets cannot interpolate, so these are declared
# for the widgets that animate with QPropertyAnimation; hover/press state
# changes are instantaneous in QSS. The shell currently animates nothing,
# which trivially satisfies reduced-motion.
MOTION_MS: Mapping[str, int] = {"fast": 150, "base": 200, "slow": 300}

# Minimum pointer-target height for buttons and list rows on desktop.
TARGET_MIN_HEIGHT = 32


def relative_luminance(hex_color: str) -> float:
    """WCAG 2.x relative luminance of an ``#rrggbb`` color."""
    digits = hex_color.lstrip("#")
    if len(digits) != 6:
        raise ValueError(f"expected #rrggbb, got {hex_color!r}.")
    channels = [int(digits[i : i + 2], 16) / 255 for i in (0, 2, 4)]

    def linear(channel: float) -> float:
        if channel <= 0.04045:
            return channel / 12.92
        return float(((channel + 0.055) / 1.055) ** 2.4)

    red, green, blue = [linear(channel) for channel in channels]
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(first: str, second: str) -> float:
    """WCAG 2.x contrast ratio between two ``#rrggbb`` colors, 1..21."""
    first_lum = relative_luminance(first)
    second_lum = relative_luminance(second)
    higher = max(first_lum, second_lum)
    lower = min(first_lum, second_lum)
    return (higher + 0.05) / (lower + 0.05)
