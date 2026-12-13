"""The block catalog: the 21st.dev-style index of the workbench UI.

Each entry names one composable block in ``prw.ui.components`` and the
tokens it consumes. This module imports no Qt so the headless console and
the tests can enumerate the registry. ``python -m prw.ui.showcase`` renders
the same catalog as a gallery window.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Block:
    """One registry entry, like one item in a component registry."""

    name: str
    module: str
    summary: str
    tokens: tuple[str, ...]


REGISTRY: tuple[Block, ...] = (
    Block(
        name="Panel",
        module="prw.ui.components",
        summary="Card container with padded 8pt-rhythm layout and a title.",
        tokens=("card", "border", "radius.xl", "space"),
    ),
    Block(
        name="BannerCard",
        module="prw.ui.components",
        summary="Accent-tinted banner for the hypothesis-class warning.",
        tokens=("accent_soft", "accent", "border", "radius.lg"),
    ),
    Block(
        name="NoteCard",
        module="prw.ui.components",
        summary="Muted card for the decision note.",
        tokens=("muted", "border", "radius.lg"),
    ),
    Block(
        name="SectionTitle",
        module="prw.ui.components",
        summary="Small caps-style label above a panel section.",
        tokens=("muted_foreground", "type.label"),
    ),
    Block(
        name="PrimaryButton",
        module="prw.ui.components",
        summary="One primary action per screen.",
        tokens=("primary", "on_primary", "ring", "radius.md", "target"),
    ),
    Block(
        name="DangerButton",
        module="prw.ui.components",
        summary="Destructive decision, visually separated from primary.",
        tokens=("danger", "on_danger", "ring", "radius.md", "target"),
    ),
    Block(
        name="GhostButton",
        module="prw.ui.components",
        summary="Subordinate action on a transparent background.",
        tokens=("border", "foreground", "ring", "radius.md", "target"),
    ),
    Block(
        name="Field",
        module="prw.ui.components",
        summary="Labeled single-line input with a visible focus ring.",
        tokens=("background", "border", "ring", "radius.md", "target"),
    ),
    Block(
        name="HypothesisList",
        module="prw.ui.components",
        summary=(
            "Monospace ranked-hypothesis rows that wrap to the column "
            "so rank, score, and status stay visible."
        ),
        tokens=("background", "border", "primary", "on_primary", "muted"),
    ),
    Block(
        name="PoolList",
        module="prw.ui.components",
        summary="Fragment-pool rows.",
        tokens=("background", "border", "primary", "on_primary", "muted"),
    ),
    Block(
        name="PlacementCanvas",
        module="prw.ui.components",
        summary="Polygon sketch of the selected placement on a paper card.",
        tokens=("paper", "anchor", "moved"),
    ),
    Block(
        name="FragmentCanvas",
        module="prw.ui.components",
        summary=(
            "Central pixel canvas: decoded TIFF rasters in a cell grid with "
            "outline, join, and assembly overlay layers, pan, zoom, home, "
            "and a scale bar in the rank frame's unit."
        ),
        tokens=(
            "background",
            "border",
            "card",
            "foreground",
            "muted_foreground",
            "anchor",
            "accent",
        ),
    ),
    Block(
        name="LayerControls",
        module="prw.ui.components",
        summary=(
            "One inspector row: a visibility checkbox plus opacity and "
            "contrast sliders for one canvas layer."
        ),
        tokens=("foreground", "muted", "border", "primary", "ring"),
    ),
)


def block_names() -> tuple[str, ...]:
    """Names of every registered block, in catalog order."""
    return tuple(block.name for block in REGISTRY)
