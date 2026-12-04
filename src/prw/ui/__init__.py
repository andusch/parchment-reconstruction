"""Token-driven UI kit for the Qt shell, organized like a component registry.

``prw.ui.tokens`` declares every color, spacing step, radius, type size,
and motion duration; ``prw.ui.stylesheet`` turns the active palette into
the application QSS; ``prw.ui.theme`` applies a mode centrally;
``prw.ui.components`` holds the composable blocks listed in
``prw.ui.registry``; ``python -m prw.ui.showcase`` renders the registry.

This package's ``__init__`` imports no Qt, so the headless ``prw`` console
can import ``prw.ui`` without a display. Only ``theme``, ``components``,
and ``showcase`` import PySide6, and only ``prw.review_qt`` imports them.
"""

from prw.ui.registry import REGISTRY, Block, block_names
from prw.ui.tokens import (
    DEFAULT_MODE,
    MODES,
    PALETTES,
    Palette,
    contrast_ratio,
    palette,
    relative_luminance,
)

__all__ = [
    "DEFAULT_MODE",
    "MODES",
    "PALETTES",
    "REGISTRY",
    "Block",
    "Palette",
    "block_names",
    "contrast_ratio",
    "palette",
    "relative_luminance",
]
