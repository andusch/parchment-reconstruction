"""Standard-library SVG writer for benchmark visualization.

Draws ground-truth fragment placements, old-pipeline results, and
new-pipeline results side by side as SVG panels. Uses only the standard
library (no SVG dependency). The output is a single SVG file with three
panels: ground truth, old pipeline assembly, new pipeline assembly.

This is evaluation-only bench tooling. Solver code paths never read this
module. All results are synthetic-fixture results.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from xml.sax.saxutils import escape

type Point = tuple[float, float]

_PANEL_WIDTH = 400
_PANEL_HEIGHT = 560
_PANEL_GAP = 20
_MARGIN = 40
_HEADER_HEIGHT = 30

_COLORS = [
    "#e6194b",
    "#3cb44b",
    "#4363d8",
    "#f58231",
    "#911eb4",
    "#42d4f4",
    "#f032e6",
    "#bfef45",
    "#fabed4",
    "#469990",
    "#dcbeff",
    "#9a6324",
]


def _polygon_points_attr(
    polygon: Sequence[Point],
    scale: float,
    offset_x: float,
    offset_y: float,
) -> str:
    """Convert polygon vertices to an SVG points attribute string."""
    parts = []
    for x, y in polygon:
        sx = offset_x + x * scale
        sy = offset_y + y * scale
        parts.append(f"{sx:.2f},{sy:.2f}")
    return " ".join(parts)


def _render_panel(
    polygons: Mapping[str, Sequence[Point]],
    *,
    title: str,
    panel_x: float,
    panel_y: float,
    page_width_mm: float,
    page_height_mm: float,
    scale: float,
) -> list[str]:
    """Render one SVG panel with labeled fragment polygons."""
    elements: list[str] = []
    # Panel border.
    elements.append(
        f'<rect x="{panel_x}" y="{panel_y}" width="{_PANEL_WIDTH}" '
        f'height="{_PANEL_HEIGHT}" fill="white" stroke="#333" stroke-width="1"/>'
    )
    # Title.
    elements.append(
        f'<text x="{panel_x + _PANEL_WIDTH / 2}" y="{panel_y + 20}" '
        f'text-anchor="middle" font-family="sans-serif" font-size="14" '
        f'font-weight="bold">{escape(title)}</text>'
    )
    # Fragments.
    for index, (frag_id, polygon) in enumerate(sorted(polygons.items())):
        color = _COLORS[index % len(_COLORS)]
        points = _polygon_points_attr(polygon, scale, panel_x, panel_y + _HEADER_HEIGHT)
        elements.append(
            f'<polygon points="{points}" fill="{color}" fill-opacity="0.6" '
            f'stroke="{color}" stroke-width="1.5"/>'
        )
        # Label at centroid.
        cx = sum(p[0] for p in polygon) / len(polygon)
        cy = sum(p[1] for p in polygon) / len(polygon)
        sx = panel_x + cx * scale
        sy = panel_y + _HEADER_HEIGHT + cy * scale
        short_id = frag_id[:8]
        elements.append(
            f'<text x="{sx:.2f}" y="{sy:.2f}" text-anchor="middle" '
            f'font-family="sans-serif" font-size="10" fill="#333">'
            f"{escape(short_id)}</text>"
        )
    return elements


def write_comparison_svg(
    path: Path,
    *,
    ground_truth: Mapping[str, Sequence[Point]],
    old_result: Mapping[str, Sequence[Point]],
    new_result: Mapping[str, Sequence[Point]],
    page_width_mm: float,
    page_height_mm: float,
    title: str = "Benchmark Comparison",
    subtitle: str = "",
) -> Path:
    """Write a three-panel SVG comparing ground truth, old, and new results.

    Each panel shows fragment polygons in page_global_mm coordinates.
    The scale is chosen to fit the page within the panel.
    """
    scale = min(
        (_PANEL_WIDTH - 2 * _MARGIN) / page_width_mm,
        (_PANEL_HEIGHT - _HEADER_HEIGHT - 2 * _MARGIN) / page_height_mm,
    )
    total_width = 3 * _PANEL_WIDTH + 2 * _PANEL_GAP + 2 * _MARGIN
    total_height = _PANEL_HEIGHT + _HEADER_HEIGHT + 2 * _MARGIN + 30

    elements: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_width}" '
        f'height="{total_height}" viewBox="0 0 {total_width} {total_height}">',
        f'<rect width="{total_width}" height="{total_height}" fill="#f5f5f5"/>',
        f'<text x="{total_width / 2}" y="25" text-anchor="middle" '
        f'font-family="sans-serif" font-size="18" font-weight="bold">'
        f"{escape(title)}</text>",
    ]
    if subtitle:
        elements.append(
            f'<text x="{total_width / 2}" y="45" text-anchor="middle" '
            f'font-family="sans-serif" font-size="12" fill="#666">'
            f"{escape(subtitle)}</text>"
        )

    panel_y = _MARGIN + 30
    panels = [
        (ground_truth, "Ground Truth", _MARGIN),
        (old_result, "Old Pipeline (v4)", _MARGIN + _PANEL_WIDTH + _PANEL_GAP),
        (
            new_result,
            "New Pipeline (v5)",
            _MARGIN + 2 * (_PANEL_WIDTH + _PANEL_GAP),
        ),
    ]
    for polygons, panel_title, panel_x in panels:
        elements.extend(
            _render_panel(
                polygons,
                title=panel_title,
                panel_x=panel_x,
                panel_y=panel_y,
                page_width_mm=page_width_mm,
                page_height_mm=page_height_mm,
                scale=scale,
            )
        )

    elements.append("</svg>")
    path.write_text("\n".join(elements), encoding="utf-8")
    return path


def polygons_from_placements(
    fragments: Mapping[str, Sequence[Point]],
    placements: Mapping[str, Mapping[str, float]],
) -> dict[str, tuple[Point, ...]]:
    """Apply placement transforms to local polygons to get page polygons.

    ``fragments`` maps fragment id to local polygon vertices.
    ``placements`` maps fragment id to a dict with ``rotation_radians``,
    ``translation_x``, ``translation_y``. Returns page-frame polygons.
    """
    result: dict[str, tuple[Point, ...]] = {}
    for frag_id, local_poly in fragments.items():
        placement = placements.get(frag_id)
        if placement is None:
            result[frag_id] = tuple(local_poly)
            continue
        rot = placement["rotation_radians"]
        tx = placement["translation_x"]
        ty = placement["translation_y"]
        cos_r = math.cos(rot)
        sin_r = math.sin(rot)
        page_poly = tuple(
            (cos_r * x - sin_r * y + tx, sin_r * x + cos_r * y + ty)
            for x, y in local_poly
        )
        result[frag_id] = page_poly
    return result
