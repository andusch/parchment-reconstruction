"""Synthetic leaf geometry and fixture rasters, version 2.

Version 2 replaces the version 1 straight-line four-rectangle cut with
recursive splitting along irregular seeded tear curves. Neighbouring
fragments share the exact same curve vertices. Each fragment receives an
independent random rotation over the full circle, so shape alone identifies
the correct arrangement only when the tear curve is informative. The page
raster is rendered at 4 pixels per millimetre so the tear shape is visible.

A harder variant adds small per-vertex boundary noise and omits one
fragment. It is reported without a target.

Version 1 in ``prw.synthetic_tear`` is unchanged and stays byte-identical.
This module reuses the version 1 TIFF writer, the fixture-destination
guard, and the canonical-JSON label store format. Joins, placements, and
the generator page are written only under the caller-supplied
``benchmarks/`` directory. Solver code must not read the BenchmarkLabel
store. Generated images are not committed.

The splitting algorithm is a recursive binary partition. Starting from the
page rectangle, the largest fragment by area is split along an irregular
polyline whose endpoints lie on two roughly opposite edges. The polyline
vertices are shared exactly by the two resulting fragments, in opposite
orders, so the tear curve is identical on both sides. Splitting stops at a
seeded fragment count between 5 and 8 inclusive.

Fragment-local coordinates follow ``docs/adr/0011-frame-conventions.md``:
the origin is the centroid of the establishing outline, ``+x`` is right,
``+y`` is down, and the unit is millimetres. Each fragment's scanned image
is its local polygon rotated by that fragment's independent seeded rotation
about the local origin. The page raster shows every fragment at its
ground-truth page position (local polygon translated to its page centroid,
no scan rotation). The placement label records the rigid transform from
the scanned local frame to the page frame: rotate by the negated scan
rotation, then translate to the page centroid.
"""

from __future__ import annotations

import math
import random
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from prw.fixture_tiff import DECODER_NAME, DECODER_VERSION
from prw.frames import CoordinateFrame
from prw.identity import ABSENT, content_id, hash_value
from prw.provenance import ProvenanceEnvelope
from prw.synthetic_tear import (
    ImageRole,
    _centroid,
    _contains,
    _fragment_level,
    _require_finite,
    _require_seed,
    _to_local,
    _uncompressed_grayscale_tiff,
    _with_id,
    _write_json,
    require_fixture_destination,
)

ALGORITHM_NAME = "synthetic_tear"
ALGORITHM_VERSION = "2"
PAGE_WIDTH_MM = 100.0
PAGE_HEIGHT_MM = 140.0
PIXELS_PER_MM = 4.0
MILLIMETRES_PER_PIXEL = 1.0 / PIXELS_PER_MM
PAGE_IMAGE_WIDTH = int(PAGE_WIDTH_MM * PIXELS_PER_MM)
PAGE_IMAGE_HEIGHT = int(PAGE_HEIGHT_MM * PIXELS_PER_MM)

_FRAGMENT_COUNT_MIN = 5
_FRAGMENT_COUNT_MAX = 8
_TEAR_VERTEX_COUNT_MIN = 8
_TEAR_VERTEX_COUNT_MAX = 16
_TEAR_MAX_DEVIATION_MM = 8.0
_SPLIT_POSITION_MIN = 0.35
_SPLIT_POSITION_MAX = 0.65
_BASE_LEVEL = 128

type Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class CutCurveV2:
    """One irregular tear curve in ``page_global_mm``.

    ``vertices`` is a polyline of at least two points. The two fragments
    separated by this curve share these vertices exactly, in opposite
    orders along their outlines.
    """

    id: uuid.UUID
    vertices: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class FragmentGeometryV2:
    """One emitted piece.

    ``local_polygon`` is the fragment mask in ``fragment_local_mm``,
    centred at the origin. ``page_polygon`` is that mask translated to the
    fragment's ground-truth page centroid, with no scan rotation.
    ``scanned_polygon`` is the local polygon rotated by ``scan_rotation``
    about the local origin; the fragment TIFF is rendered from it.
    ``scan_rotation`` is the independent seeded rotation of this fragment.
    """

    id: uuid.UUID
    outline_revision_id: uuid.UUID
    frame: CoordinateFrame
    page_polygon: tuple[Point, ...]
    local_polygon: tuple[Point, ...]
    scanned_polygon: tuple[Point, ...]
    page_centroid: Point
    scan_rotation: float


@dataclass(frozen=True, slots=True)
class JoinLabelV2:
    """A fixture join. This is a BenchmarkLabel, not a project hypothesis."""

    id: uuid.UUID
    fragment_ids: tuple[uuid.UUID, uuid.UUID]
    cut_curve_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class PlacementLabelV2:
    """A rigid placement in ``page_global_mm``.

    The transform maps the fragment's scanned local frame onto the page
    frame: rotate by ``rotation_radians`` (the negated scan rotation),
    then translate by ``(translation_x, translation_y)`` (the page
    centroid).
    """

    id: uuid.UUID
    fragment_id: uuid.UUID
    rotation_radians: float
    translation_x: float
    translation_y: float


@dataclass(frozen=True, slots=True)
class PageLabelV2:
    """The generator page polygon in ``page_global_mm``."""

    id: uuid.UUID
    polygon: tuple[Point, ...]
    millimetres_per_pixel: float
    fragment_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class GeneratedImageV2:
    """One fixture TIFF named in the image manifest."""

    role: ImageRole
    name: str
    content_hash: str
    byte_length: int
    width: int
    height: int
    fragment_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class SyntheticLeafV2:
    """Polygons, cuts, labels, and fixture images for one seeded leaf."""

    page: PageLabelV2
    page_frame: CoordinateFrame
    cut_curves: tuple[CutCurveV2, ...]
    fragments: tuple[FragmentGeometryV2, ...]
    joins: tuple[JoinLabelV2, ...]
    placements: tuple[PlacementLabelV2, ...]
    envelope: ProvenanceEnvelope
    images: tuple[GeneratedImageV2, ...] = ()
    fragment_count_target: int = 0
    boundary_noise_mm: float = 0.0
    missing_fragment_count: int = 0


# ---------------------------------------------------------------------------
# Polygon geometry helpers
# ---------------------------------------------------------------------------


def _signed_area(polygon: Sequence[Point]) -> float:
    total = 0.0
    count = len(polygon)
    for index, point in enumerate(polygon):
        nxt = polygon[(index + 1) % count]
        total += point[0] * nxt[1] - nxt[0] * point[1]
    return total / 2.0


def _area(polygon: Sequence[Point]) -> float:
    return abs(_signed_area(polygon))


def _ccw(polygon: Sequence[Point]) -> tuple[Point, ...]:
    points = tuple(polygon)
    if _signed_area(points) < 0.0:
        return tuple(reversed(points))
    return points


def _polygon_bounds(polygon: Sequence[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in polygon]
    ys = [p[1] for p in polygon]
    return min(xs), min(ys), max(xs), max(ys)


def _point_on_edge(polygon: Sequence[Point], edge_index: int, t: float) -> Point:
    count = len(polygon)
    start = polygon[edge_index]
    end = polygon[(edge_index + 1) % count]
    return (
        start[0] + t * (end[0] - start[0]),
        start[1] + t * (end[1] - start[1]),
    )


def _locate_on_boundary(
    polygon: Sequence[Point], point: Point, tolerance: float = 1e-9
) -> tuple[int, float]:
    """Return ``(edge_index, t)`` for a point on the polygon boundary.

    When the point coincides with a vertex, the edge starting at that
    vertex is returned with ``t = 0.0``, so boundary chains do not
    duplicate the vertex.
    """
    count = len(polygon)
    # First pass: check for exact vertex match.
    for index in range(count):
        vertex = polygon[index]
        if math.hypot(point[0] - vertex[0], point[1] - vertex[1]) <= tolerance:
            return index, 0.0
    best_edge = -1
    best_t = 0.0
    best_distance = math.inf
    for edge_index in range(count):
        start = polygon[edge_index]
        end = polygon[(edge_index + 1) % count]
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        length_sq = dx * dx + dy * dy
        if length_sq == 0.0:
            continue
        t = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length_sq
        t_clamped = max(0.0, min(1.0, t))
        proj_x = start[0] + t_clamped * dx
        proj_y = start[1] + t_clamped * dy
        distance = math.hypot(point[0] - proj_x, point[1] - proj_y)
        if distance < best_distance:
            best_distance = distance
            best_edge = edge_index
            best_t = t_clamped
    if best_edge < 0 or best_distance > tolerance:
        raise ValueError("Curve endpoint is not on the polygon boundary.")
    return best_edge, best_t


def _boundary_chain(
    polygon: Sequence[Point],
    start_edge: int,
    start_t: float,
    end_edge: int,
    end_t: float,
) -> list[Point]:
    """Extract the forward boundary chain from start to end.

    The chain starts at the point on ``start_edge`` at ``start_t``, follows
    the polygon forward (wrapping), and ends at the point on ``end_edge``
    at ``end_t``. Both endpoints are included.
    """
    count = len(polygon)
    start_point = _point_on_edge(polygon, start_edge, start_t)
    end_point = _point_on_edge(polygon, end_edge, end_t)
    chain: list[Point] = [start_point]
    current_edge = start_edge
    # Walk forward from start_edge until we reach end_edge.
    while True:
        next_vertex_index = (current_edge + 1) % count
        next_vertex = polygon[next_vertex_index]
        if current_edge == end_edge:
            # The end point is on this edge; append it and stop.
            chain.append(end_point)
            break
        chain.append(next_vertex)
        current_edge = next_vertex_index
        if len(chain) > count + 2:
            raise ValueError("Boundary chain did not terminate.")
    return chain


def _split_polygon(
    polygon: Sequence[Point], curve: Sequence[Point]
) -> tuple[tuple[Point, ...], tuple[Point, ...]]:
    """Split ``polygon`` along ``curve`` into two polygons.

    ``curve[0]`` and ``curve[-1]`` must lie on the polygon boundary. The
    two output polygons share the curve vertices exactly: one traverses
    the curve forward, the other in reverse. Both outputs are normalized
    to counter-clockwise winding.
    """
    points = _ccw(polygon)
    curve_points = tuple(curve)
    if len(curve_points) < 2:
        raise ValueError("A tear curve has at least two vertices.")
    start_edge, start_t = _locate_on_boundary(points, curve_points[0])
    end_edge, end_t = _locate_on_boundary(points, curve_points[-1])
    if start_edge == end_edge:
        raise ValueError("Curve endpoints are on the same edge.")

    forward_chain = _boundary_chain(points, start_edge, start_t, end_edge, end_t)
    backward_chain = _boundary_chain(points, end_edge, end_t, start_edge, start_t)
    interior = list(curve_points[1:-1])

    poly_a = _ccw(tuple(forward_chain) + tuple(reversed(interior)))
    poly_b = _ccw(tuple(backward_chain) + tuple(interior))
    if len(poly_a) < 3 or len(poly_b) < 3:
        raise ValueError("Split produced a degenerate polygon.")
    if _area(poly_a) < 1e-9 or _area(poly_b) < 1e-9:
        raise ValueError("Split produced a zero-area polygon.")
    return poly_a, poly_b


def _orient(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_properly_cross(a: Point, b: Point, c: Point, d: Point) -> bool:
    o1 = _orient(a, b, c)
    o2 = _orient(a, b, d)
    o3 = _orient(c, d, a)
    o4 = _orient(c, d, b)
    return (o1 * o2 < 0.0) and (o3 * o4 < 0.0)


def _is_simple_polygon(polygon: Sequence[Point]) -> bool:
    """Return True when no two non-adjacent edges properly cross."""
    points = tuple(polygon)
    count = len(points)
    if count < 3:
        return False
    for i in range(count):
        a = points[i]
        b = points[(i + 1) % count]
        for j in range(i + 2, count):
            if (j + 1) % count == i:
                continue
            c = points[j]
            d = points[(j + 1) % count]
            if _segments_properly_cross(a, b, c, d):
                return False
    return True


def _segment_inside_polygon(polygon: Sequence[Point], a: Point, b: Point) -> bool:
    """Return True when the open segment (a, b) stays inside the polygon.

    The segment must not properly cross any polygon edge. Endpoints may lie
    on the boundary. Used to find visibility-safe split diagonals.
    """
    points = tuple(polygon)
    count = len(points)
    for i in range(count):
        c = points[i]
        d = points[(i + 1) % count]
        # Skip edges incident to a or b.
        if c in (a, b) or d in (a, b):
            continue
        if _segments_properly_cross(a, b, c, d):
            return False
    # Also check the midpoint is inside (handles concave cases where the
    # segment exits and re-enters without a proper crossing).
    mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    return _contains(mid[0], mid[1], points)


def _find_visible_vertex_pairs(
    polygon: Sequence[Point],
) -> list[tuple[int, int]]:
    """Return all pairs of vertex indices that are mutually visible.

    Two vertices are mutually visible when the open segment between them
    stays inside the polygon. Adjacent vertices (sharing an edge) are
    excluded.
    """
    points = tuple(polygon)
    count = len(points)
    pairs: list[tuple[int, int]] = []
    for i in range(count):
        for j in range(i + 2, count):
            if i == 0 and j == count - 1:
                continue  # Adjacent via wraparound.
            if _segment_inside_polygon(points, points[i], points[j]):
                pairs.append((i, j))
    return pairs


def _generate_tear_curve(
    polygon: Sequence[Point], rng: random.Random, max_deviation: float
) -> tuple[Point, ...]:
    """Generate an irregular tear curve across ``polygon``.

    The curve runs between two mutually visible vertices, so the straight
    diagonal stays inside the polygon. Intermediate vertices are displaced
    perpendicular to the diagonal by a seeded uniform jitter bounded by
    ``max_deviation``. The caller validates the split and reduces
    ``max_deviation`` on failure.
    """
    pairs = _find_visible_vertex_pairs(polygon)
    if not pairs:
        raise ValueError("No mutually visible vertex pair exists.")
    points = tuple(polygon)
    count = len(points)

    # Prefer pairs that are far apart along the boundary for balanced splits.
    def boundary_distance(pair: tuple[int, int]) -> int:
        i, j = pair
        forward = (j - i) % count
        backward = (i - j) % count
        return min(forward, backward)

    max_dist = max(boundary_distance(p) for p in pairs)
    # Keep pairs at least half the maximum boundary distance.
    candidates = [p for p in pairs if boundary_distance(p) >= max_dist // 2]
    if not candidates:
        candidates = pairs
    idx_a, idx_b = candidates[rng.randrange(len(candidates))]
    start = points[idx_a]
    end = points[idx_b]

    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length = math.hypot(dx, dy)
    if length < 1e-9:
        raise ValueError("Tear curve endpoints coincide.")
    perp_x = -dy / length
    perp_y = dx / length

    vertex_count = rng.randint(_TEAR_VERTEX_COUNT_MIN, _TEAR_VERTEX_COUNT_MAX)
    interior_count = vertex_count - 2
    curve: list[Point] = [start]
    for i in range(1, interior_count + 1):
        fraction = i / (interior_count + 1)
        base_x = start[0] + fraction * dx
        base_y = start[1] + fraction * dy
        jitter = rng.uniform(-max_deviation, max_deviation)
        curve.append((base_x + perp_x * jitter, base_y + perp_y * jitter))
    curve.append(end)
    return tuple(curve)


def _apply_boundary_noise(
    polygon: Sequence[Point], noise_mm: float, rng: random.Random
) -> tuple[Point, ...]:
    """Displace each vertex by a seeded perpendicular jitter.

    Used only by the harder variant. The noise is applied independently per
    fragment, so shared tear curves no longer match exactly.
    """
    if noise_mm <= 0.0:
        return tuple(polygon)
    points = tuple(polygon)
    count = len(points)
    noisy: list[Point] = []
    for index, point in enumerate(points):
        prev_point = points[(index - 1) % count]
        next_point = points[(index + 1) % count]
        dx = next_point[0] - prev_point[0]
        dy = next_point[1] - prev_point[1]
        length = math.hypot(dx, dy)
        if length < 1e-12:
            noisy.append(point)
            continue
        perp_x = -dy / length
        perp_y = dx / length
        jitter = rng.uniform(-noise_mm, noise_mm)
        noisy.append((point[0] + perp_x * jitter, point[1] + perp_y * jitter))
    return tuple(noisy)


def _split_page_recursive(
    rng: random.Random, target_count: int
) -> tuple[list[tuple[Point, ...]], list[tuple[Point, ...]]]:
    """Split the page rectangle into ``target_count`` fragments.

    Returns the fragment polygons (in ``page_global_mm``) and the tear
    curves. Each tear curve is shared exactly by the two fragments it
    separates. Splits are validated: if a tear curve produces
    self-intersecting sub-polygons, the jitter is halved and retried,
    falling back to a straight cut after several retries.
    """
    page = (
        (0.0, 0.0),
        (PAGE_WIDTH_MM, 0.0),
        (PAGE_WIDTH_MM, PAGE_HEIGHT_MM),
        (0.0, PAGE_HEIGHT_MM),
    )
    fragments: list[tuple[Point, ...]] = [page]
    curves: list[tuple[Point, ...]] = []

    while len(fragments) < target_count:
        largest_index = max(range(len(fragments)), key=lambda i: _area(fragments[i]))
        polygon = fragments[largest_index]
        deviation = _TEAR_MAX_DEVIATION_MM
        split_done = False
        for _attempt in range(8):
            curve = _generate_tear_curve(polygon, rng, deviation)
            try:
                poly_a, poly_b = _split_polygon(polygon, curve)
            except ValueError:
                deviation *= 0.5
                continue
            if _is_simple_polygon(poly_a) and _is_simple_polygon(poly_b):
                fragments[largest_index] = poly_a
                fragments.append(poly_b)
                curves.append(curve)
                split_done = True
                break
            deviation *= 0.5
        if not split_done:
            raise ValueError("Could not produce a simple split after maximum retries.")

    return fragments, curves


# ---------------------------------------------------------------------------
# Fragment construction
# ---------------------------------------------------------------------------


def _rotate_about_origin(
    polygon: Sequence[Point], rotation: float
) -> tuple[Point, ...]:
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    return tuple(
        (
            x * cosine - y * sine,
            x * sine + y * cosine,
        )
        for x, y in polygon
    )


def _translate(polygon: Sequence[Point], offset: Point) -> tuple[Point, ...]:
    return tuple((x + offset[0], y + offset[1]) for x, y in polygon)


def _build_fragment(
    page_polygon_unrotated: tuple[Point, ...],
    scan_rotation: float,
    boundary_noise_mm: float,
    rng: random.Random,
) -> FragmentGeometryV2:
    """Build one fragment from its ground-truth page polygon.

    The page polygon is the fragment's region in ``page_global_mm``. The
    local polygon is centred at the page centroid. The scanned polygon is
    the local polygon rotated by ``scan_rotation``. Boundary noise, when
    positive, displaces local-polygon vertices before rotation.
    """
    centroid = _centroid(page_polygon_unrotated)
    local = _to_local(page_polygon_unrotated, centroid)
    if boundary_noise_mm > 0.0:
        local = _apply_boundary_noise(local, boundary_noise_mm, rng)
        # Re-centre after noise so the local origin stays the centroid.
        noise_centroid = _centroid(local)
        local = _to_local(local, noise_centroid)
    local = _ccw(local)
    scanned = _rotate_about_origin(local, scan_rotation)
    page_polygon = _translate(local, centroid)

    fragment_id = content_id(
        {"kind": "fragment_v2", "local_polygon": local, "page_centroid": centroid}
    )
    outline_revision_id = content_id({"kind": "outline_v2", "local_polygon": local})
    frame = CoordinateFrame.fragment_local_mm(
        owner_id=fragment_id,
        establishing_outline_revision_id=outline_revision_id,
        polygon=local,
    )
    return FragmentGeometryV2(
        id=fragment_id,
        outline_revision_id=outline_revision_id,
        frame=frame,
        page_polygon=page_polygon,
        local_polygon=local,
        scanned_polygon=scanned,
        page_centroid=centroid,
        scan_rotation=scan_rotation,
    )


# ---------------------------------------------------------------------------
# Label construction
# ---------------------------------------------------------------------------


def _build_placements(
    fragments: Sequence[FragmentGeometryV2],
) -> tuple[PlacementLabelV2, ...]:
    """Build placement labels mapping scanned local frames to the page."""
    labels: list[PlacementLabelV2] = []
    for fragment in fragments:
        # The scanned local frame is rotated by scan_rotation relative to
        # the page. To place the fragment on the page, rotate by the
        # negated scan rotation, then translate to the page centroid.
        rotation = -fragment.scan_rotation
        # Wrap to (-pi, pi] for canonical storage.
        rotation = math.atan2(math.sin(rotation), math.cos(rotation))
        if rotation == 0.0:
            rotation = 0.0
        body = {
            "kind": "placement",
            "fragment_id": fragment.id,
            "rotation_radians": rotation,
            "translation_x": fragment.page_centroid[0],
            "translation_y": fragment.page_centroid[1],
        }
        labels.append(
            PlacementLabelV2(
                id=content_id(body),
                fragment_id=fragment.id,
                rotation_radians=rotation,
                translation_x=fragment.page_centroid[0],
                translation_y=fragment.page_centroid[1],
            )
        )
    return tuple(labels)


def _build_page_label(fragment_ids: tuple[uuid.UUID, ...]) -> PageLabelV2:
    polygon = (
        (0.0, 0.0),
        (PAGE_WIDTH_MM, 0.0),
        (PAGE_WIDTH_MM, PAGE_HEIGHT_MM),
        (0.0, PAGE_HEIGHT_MM),
    )
    body = {
        "kind": "page",
        "polygon": polygon,
        "millimetres_per_pixel": MILLIMETRES_PER_PIXEL,
        "fragment_ids": fragment_ids,
    }
    return PageLabelV2(
        id=content_id(body),
        polygon=polygon,
        millimetres_per_pixel=MILLIMETRES_PER_PIXEL,
        fragment_ids=fragment_ids,
    )


# ---------------------------------------------------------------------------
# Raster rendering (optimized for 4 px/mm)
# ---------------------------------------------------------------------------


def _covered_pixels_on_grid(
    polygon: Sequence[Point],
    *,
    grid_width: int,
    grid_height: int,
    offset_x_mm: float = 0.0,
    offset_y_mm: float = 0.0,
) -> tuple[tuple[int, int], ...]:
    """Return pixels on a local grid whose centers lie inside ``polygon``.

    The grid origin in millimetres is ``(offset_x_mm, offset_y_mm)``. Pixel
    ``(column, row)`` has its centre at
    ``(offset_x_mm + (column + 0.5) * MILLIMETRES_PER_PIXEL,
    offset_y_mm + (row + 0.5) * MILLIMETRES_PER_PIXEL)``. Only pixels inside
    the polygon's bounding box are tested.
    """
    min_x, min_y, max_x, max_y = _polygon_bounds(polygon)
    col_min = max(0, math.floor((min_x - offset_x_mm) / MILLIMETRES_PER_PIXEL) - 1)
    col_max = min(
        grid_width - 1, math.ceil((max_x - offset_x_mm) / MILLIMETRES_PER_PIXEL) + 1
    )
    row_min = max(0, math.floor((min_y - offset_y_mm) / MILLIMETRES_PER_PIXEL) - 1)
    row_max = min(
        grid_height - 1, math.ceil((max_y - offset_y_mm) / MILLIMETRES_PER_PIXEL) + 1
    )
    covered: list[tuple[int, int]] = []
    for row in range(row_min, row_max + 1):
        y_mm = offset_y_mm + (row + 0.5) * MILLIMETRES_PER_PIXEL
        for column in range(col_min, col_max + 1):
            x_mm = offset_x_mm + (column + 0.5) * MILLIMETRES_PER_PIXEL
            if _contains(x_mm, y_mm, polygon):
                covered.append((column, row))
    return tuple(covered)


def _render_fragment_samples(
    fragment: FragmentGeometryV2,
    index: int,
    count: int,
    lighting_variation: float,
) -> tuple[bytes, int, int]:
    """Render one fragment TIFF from its scanned polygon on a local grid.

    The scanned polygon is centred at the local origin, so the grid offset
    is the polygon's bounding-box minimum. The image is cropped to the
    covered pixels.
    """
    polygon = fragment.scanned_polygon
    min_x, min_y, _max_x, _max_y = _polygon_bounds(polygon)
    offset_x = math.floor(min_x / MILLIMETRES_PER_PIXEL) * MILLIMETRES_PER_PIXEL
    offset_y = math.floor(min_y / MILLIMETRES_PER_PIXEL) * MILLIMETRES_PER_PIXEL
    max_x, max_y = _polygon_bounds(polygon)[2], _polygon_bounds(polygon)[3]
    grid_width = math.ceil((max_x - offset_x) / MILLIMETRES_PER_PIXEL) + 2
    grid_height = math.ceil((max_y - offset_y) / MILLIMETRES_PER_PIXEL) + 2
    covered = _covered_pixels_on_grid(
        polygon,
        grid_width=grid_width,
        grid_height=grid_height,
        offset_x_mm=offset_x,
        offset_y_mm=offset_y,
    )
    if not covered:
        raise ValueError("The painted polygon covers no pixel.")
    origin_x = min(pixel[0] for pixel in covered)
    origin_y = min(pixel[1] for pixel in covered)
    width = max(pixel[0] for pixel in covered) - origin_x + 1
    height = max(pixel[1] for pixel in covered) - origin_y + 1
    samples = bytearray(width * height)
    level = _fragment_level(index, count, lighting_variation)
    for column, row in covered:
        samples[(row - origin_y) * width + (column - origin_x)] = level
    return bytes(samples), width, height


def _render_page_samples(
    fragments: Sequence[FragmentGeometryV2], lighting_variation: float
) -> bytes:
    """Render the page TIFF from ground-truth page polygons."""
    count = len(fragments)
    samples = bytearray(PAGE_IMAGE_WIDTH * PAGE_IMAGE_HEIGHT)
    for index, fragment in enumerate(fragments):
        level = _fragment_level(index, count, lighting_variation)
        covered = _covered_pixels_on_grid(
            fragment.page_polygon,
            grid_width=PAGE_IMAGE_WIDTH,
            grid_height=PAGE_IMAGE_HEIGHT,
        )
        for column, row in covered:
            samples[row * PAGE_IMAGE_WIDTH + column] = level
    return bytes(samples)


def _write_fixture_images_v2(
    directory: Path,
    leaf: SyntheticLeafV2,
    lighting_variation: float,
) -> tuple[GeneratedImageV2, ...]:
    directory.mkdir(parents=True, exist_ok=True)
    page_samples = _render_page_samples(leaf.fragments, lighting_variation)
    page_payload = _uncompressed_grayscale_tiff(
        PAGE_IMAGE_WIDTH, PAGE_IMAGE_HEIGHT, page_samples
    )
    (directory / "page.tif").write_bytes(page_payload)
    images: list[GeneratedImageV2] = [
        GeneratedImageV2(
            role="page",
            name="page.tif",
            content_hash=hash_value(page_payload),
            byte_length=len(page_payload),
            width=PAGE_IMAGE_WIDTH,
            height=PAGE_IMAGE_HEIGHT,
            fragment_id=None,
        )
    ]
    count = len(leaf.fragments)
    for index, fragment in enumerate(leaf.fragments):
        samples, width, height = _render_fragment_samples(
            fragment, index, count, lighting_variation
        )
        payload = _uncompressed_grayscale_tiff(width, height, samples)
        name = f"fragment-{fragment.id}.tif"
        (directory / name).write_bytes(payload)
        images.append(
            GeneratedImageV2(
                role="fragment",
                name=name,
                content_hash=hash_value(payload),
                byte_length=len(payload),
                width=width,
                height=height,
                fragment_id=fragment.id,
            )
        )
    manifest_entries = []
    for image in images:
        entry: dict[str, Any] = {
            "role": image.role,
            "name": image.name,
            "content_hash": image.content_hash,
            "byte_length": image.byte_length,
            "width": image.width,
            "height": image.height,
        }
        if image.fragment_id is not None:
            entry["fragment_id"] = image.fragment_id
        manifest_entries.append(entry)
    _write_json(directory / "image_manifest.json", {"images": manifest_entries})
    return tuple(images)


def _page_body_v2(page: PageLabelV2) -> dict[str, Any]:
    return {
        "kind": "page",
        "polygon": page.polygon,
        "millimetres_per_pixel": page.millimetres_per_pixel,
        "fragment_ids": page.fragment_ids,
    }


def _placement_body_v2(label: PlacementLabelV2) -> dict[str, Any]:
    return {
        "kind": "placement",
        "fragment_id": label.fragment_id,
        "rotation_radians": label.rotation_radians,
        "translation_x": label.translation_x,
        "translation_y": label.translation_y,
    }


def _join_body_v2(label: JoinLabelV2) -> dict[str, Any]:
    return {
        "kind": "join",
        "fragment_ids": label.fragment_ids,
        "cut_curve_id": label.cut_curve_id,
    }


def _write_benchmark_store_v2(directory: Path, leaf: SyntheticLeafV2) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    labels: list[dict[str, Any]] = [
        _with_id(_page_body_v2(leaf.page), leaf.page.id),
    ]
    labels.extend(
        _with_id(_placement_body_v2(label), label.id) for label in leaf.placements
    )
    labels.extend(_with_id(_join_body_v2(label), label.id) for label in leaf.joins)
    _write_json(directory / "labels.json", labels)
    provenance = leaf.envelope.content_mapping()
    provenance["id"] = leaf.envelope.id
    _write_json(directory / "provenance.json", provenance)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def generate_synthetic_leaf_v2(
    benchmarks_dir: Path,
    *,
    images_dir: Path,
    boundary_noise_mm: float,
    missing_fragment_count: int,
    lighting_variation: float,
    random_seed: int,
    code_version: str,
) -> SyntheticLeafV2:
    """Generate one version-2 leaf, its TIFF bytes, and BenchmarkLabel rows.

    ``boundary_noise_mm`` at 0 produces a clean page. A positive value
    applies independent per-vertex perpendicular noise to each fragment's
    local polygon (the harder variant). ``missing_fragment_count`` omits
    that many fragments from the emitted set. The fragment count target is
    drawn from the seeded RNG in ``[5, 8]``. Each fragment receives an
    independent seeded rotation over the full circle.
    """
    require_fixture_destination(benchmarks_dir)
    require_fixture_destination(images_dir)
    _require_seed(random_seed)
    _require_finite("boundary_noise_mm", boundary_noise_mm)
    if boundary_noise_mm < 0.0:
        raise ValueError("boundary_noise_mm is zero or positive.")
    if (
        isinstance(missing_fragment_count, bool)
        or not isinstance(missing_fragment_count, int)
        or missing_fragment_count < 0
    ):
        raise ValueError("missing_fragment_count is a non-negative integer.")
    _require_finite("lighting_variation", lighting_variation)
    if not isinstance(code_version, str) or code_version == "":
        raise ValueError("code_version is required.")

    parameters = {
        "boundary_noise_mm": boundary_noise_mm,
        "lighting_variation": lighting_variation,
        "missing_fragment_count": missing_fragment_count,
        "fragment_count_min": _FRAGMENT_COUNT_MIN,
        "fragment_count_max": _FRAGMENT_COUNT_MAX,
        "pixels_per_mm": PIXELS_PER_MM,
        "tear_max_deviation_mm": _TEAR_MAX_DEVIATION_MM,
        "tear_vertex_count_min": _TEAR_VERTEX_COUNT_MIN,
        "tear_vertex_count_max": _TEAR_VERTEX_COUNT_MAX,
    }
    envelope = ProvenanceEnvelope.create(
        source_hashes=(),
        parameters=parameters,
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=DECODER_NAME,
        decoder_version=DECODER_VERSION,
        model_hash=ABSENT,
        random_seed=random_seed,
    )

    rng = random.Random(random_seed)
    target_count = rng.randint(_FRAGMENT_COUNT_MIN, _FRAGMENT_COUNT_MAX)
    if missing_fragment_count >= target_count:
        raise ValueError("missing_fragment_count must be less than the fragment count.")

    page_polygons, _split_curves = _split_page_recursive(rng, target_count)

    # Draw independent scan rotations and build fragments.
    omitted_indices: set[int] = set()
    if missing_fragment_count > 0:
        omitted_indices = set(rng.sample(range(target_count), missing_fragment_count))

    all_fragments: list[FragmentGeometryV2] = []
    for index in range(target_count):
        scan_rotation = rng.uniform(0.0, 2.0 * math.pi)
        fragment = _build_fragment(
            page_polygons[index],
            scan_rotation,
            boundary_noise_mm,
            rng,
        )
        all_fragments.append(fragment)

    present_fragments = tuple(
        f for i, f in enumerate(all_fragments) if i not in omitted_indices
    )

    joins, cut_curve_records = _build_joins_v2(
        all_fragments, page_polygons, omitted_indices
    )
    placements = _build_placements(present_fragments)
    page = _build_page_label(tuple(f.id for f in present_fragments))
    fixture_id = content_id(
        {"parameter_hash": envelope.parameter_hash, "random_seed": random_seed}
    )
    draft = SyntheticLeafV2(
        page=page,
        page_frame=CoordinateFrame.page_global_mm(owner_id=fixture_id),
        cut_curves=cut_curve_records,
        fragments=present_fragments,
        joins=joins,
        placements=placements,
        envelope=envelope,
        fragment_count_target=target_count,
        boundary_noise_mm=boundary_noise_mm,
        missing_fragment_count=missing_fragment_count,
    )
    images = _write_fixture_images_v2(images_dir, draft, lighting_variation)
    leaf = replace(draft, images=images)
    _write_benchmark_store_v2(benchmarks_dir, leaf)
    return leaf


def _build_joins_v2(
    all_fragments: Sequence[FragmentGeometryV2],
    all_page_polygons: Sequence[tuple[Point, ...]],
    omitted_indices: set[int],
) -> tuple[tuple[JoinLabelV2, ...], tuple[CutCurveV2, ...]]:
    """Build join labels and cut curves from shared boundary vertices.

    Two present fragments are adjacent when their ground-truth page polygons
    share at least two vertices (a boundary chain). The shared chain is
    recorded as the cut curve for the join label. This direct adjacency
    approach stays correct under recursive splitting, where an earlier tear
    curve is subdivided by later splits on either side.
    """
    present_indices = [i for i in range(len(all_fragments)) if i not in omitted_indices]
    labels: list[JoinLabelV2] = []
    cut_curves: list[CutCurveV2] = []
    for pos_a, idx_a in enumerate(present_indices):
        keys_a = {(round(p[0], 9), round(p[1], 9)) for p in all_page_polygons[idx_a]}
        for idx_b in present_indices[pos_a + 1 :]:
            keys_b = {
                (round(p[0], 9), round(p[1], 9)) for p in all_page_polygons[idx_b]
            }
            shared_keys = keys_a & keys_b
            if len(shared_keys) < 2:
                continue
            chain = _extract_shared_chain(all_page_polygons[idx_a], shared_keys)
            if len(chain) < 2:
                continue
            cut_curve_id = content_id({"kind": "cut_v2", "vertices": chain})
            cut_curves.append(CutCurveV2(id=cut_curve_id, vertices=chain))
            first = all_fragments[idx_a]
            second = all_fragments[idx_b]
            earlier, later = sorted((first.id, second.id), key=str)
            body = {
                "kind": "join",
                "fragment_ids": (earlier, later),
                "cut_curve_id": cut_curve_id,
            }
            labels.append(
                JoinLabelV2(
                    id=content_id(body),
                    fragment_ids=(earlier, later),
                    cut_curve_id=cut_curve_id,
                )
            )
    ordered_labels = tuple(sorted(labels, key=lambda label: str(label.id)))
    ordered_curves = tuple(sorted(cut_curves, key=lambda curve: str(curve.id)))
    return ordered_labels, ordered_curves


def _extract_shared_chain(
    polygon: Sequence[Point], shared_keys: set[tuple[float, float]]
) -> tuple[Point, ...]:
    """Return the longest contiguous run of shared vertices along ``polygon``."""
    count = len(polygon)
    best_run: list[Point] = []
    current_run: list[Point] = []
    for index in range(count * 2):
        point = polygon[index % count]
        key = (round(point[0], 9), round(point[1], 9))
        if key in shared_keys:
            current_run.append(point)
            if len(current_run) > len(best_run):
                best_run = list(current_run)
        else:
            current_run = []
    return tuple(best_run)
