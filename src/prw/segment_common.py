"""Low-level mask scanning shared by the pure and vectorized segmenters.

``prw.segment`` keeps the reference pure-Python path and dispatches large
rasters to ``prw.segment_fast``. Both paths must produce byte-identical
masks, regions, outlines, and analysis details, so the primitives they
share live here, in one place:

- the treatment name constants and the failure-kind vocabulary,
- the numeric constants of the ``frame_mode_support`` mount rule,
- the clockwise Moore-neighborhood outer-boundary walk, and
- the one-pixel frame histogram, Otsu split, and mode.

The walk traces pixel centers. It starts at the topmost, then leftmost,
foreground sample and moves clockwise through the Moore neighborhood,
keeping the samples where the walk direction changes. ``None`` means the
boundary does not yield a polygon. These functions are internal. They are
not a stable public API.
"""

from __future__ import annotations

from typing import Literal

FILL_WITHOUT_4_INTERIOR = "fill_without_4_interior"
NOT_ABOVE_FRAME_SPLIT = "not_above_frame_split"
FRAME_MODE_SUPPORT = "frame_mode_support"
# Added to the frame's modal luminance. 28 and 36 also separated these
# mounted cuttings; 40 crossed into the leaf on the second scan.
_MAT_MODE_OFFSET = 32
# A component whose chebyshev distance to background is at most this
# value contains no 3 by 3 block.
_SUPPORT_INRADIUS = 1
# Residue that never reaches deeper than shorter_side / this divisor.
_FRAME_INSET_DIVISOR = 10

SegmentationFailureKind = Literal[
    "no_foreground",
    "multiple_components",
    "hole",
    "degenerate_boundary",
]

# Clockwise Moore neighborhood, starting at north. +x is right and +y is down.
_MOORE = (
    (0, -1),
    (1, -1),
    (1, 0),
    (1, 1),
    (0, 1),
    (-1, 1),
    (-1, 0),
    (-1, -1),
)


def _on_mask(
    mask: bytes | bytearray, width: int, height: int, x_coord: int, y_coord: int
) -> bool:
    return (
        0 <= x_coord < width
        and 0 <= y_coord < height
        and mask[y_coord * width + x_coord] == 1
    )


def outer_boundary_from_start(
    mask: bytes | bytearray,
    width: int,
    height: int,
    start: tuple[int, int],
) -> tuple[tuple[int, int], ...] | None:
    """Trace direction changes on the outer boundary from a known start.

    The start must be a foreground sample of ``mask``. ``None`` means the
    boundary does not yield a polygon. A ``RuntimeError`` from the walk
    propagates to the caller, which records it as a boundary error.
    """
    boundary = _moore_boundary(mask, width, height, start)
    corners = _direction_changes(boundary)
    if len(corners) < 3 or corners[0] != start:
        return None
    return corners


def _outer_boundary(
    mask: bytes | bytearray, width: int, height: int
) -> tuple[tuple[int, int], ...] | None:
    """Trace direction changes on the outer boundary.

    The walk starts at the topmost, then leftmost, foreground sample and
    moves clockwise through the Moore neighborhood. ``None`` means the
    boundary does not yield a polygon.
    """
    start: tuple[int, int] | None = None
    for y_coord in range(height):
        for x_coord in range(width):
            if mask[y_coord * width + x_coord]:
                start = (x_coord, y_coord)
                break
        if start is not None:
            break
    if start is None:
        return None
    return outer_boundary_from_start(mask, width, height, start)


def _moore_boundary(
    mask: bytes | bytearray,
    width: int,
    height: int,
    start: tuple[int, int],
) -> tuple[tuple[int, int], ...]:
    start_x, start_y = start
    boundary = [start]
    x_coord, y_coord = start
    # Enter from the north, then take the next clockwise neighbor.
    direction = 1
    examined = 0
    limit = width * height * 8
    steps = 0
    while steps < limit:
        steps += 1
        dx_coord, dy_coord = _MOORE[direction]
        next_x = x_coord + dx_coord
        next_y = y_coord + dy_coord
        if (next_x, next_y) == (start_x, start_y) and len(boundary) > 1:
            return tuple(boundary)
        if _on_mask(mask, width, height, next_x, next_y):
            boundary.append((next_x, next_y))
            x_coord, y_coord = next_x, next_y
            direction = ((direction + 4) % 8 + 1) % 8
            examined = 0
            continue
        direction = (direction + 1) % 8
        examined += 1
        if examined >= 8:
            return tuple(boundary)
    raise RuntimeError("The outer-boundary trace did not close.")


def _direction_changes(
    boundary: tuple[tuple[int, int], ...],
) -> tuple[tuple[int, int], ...]:
    count = len(boundary)
    if count < 3:
        return boundary
    kept: list[tuple[int, int]] = []
    for index, current in enumerate(boundary):
        previous = boundary[(index - 1) % count]
        nxt = boundary[(index + 1) % count]
        incoming = (current[0] - previous[0], current[1] - previous[1])
        outgoing = (nxt[0] - current[0], nxt[1] - current[1])
        if incoming != outgoing:
            kept.append(current)
    return tuple(kept)


def _frame_mode(samples: bytes, width: int, height: int) -> int:
    """Return the most common one-pixel frame luminance.

    Ties keep the lower luminance. A frame of one luminance returns that
    value.
    """
    histogram, _count = _frame_histogram(samples, width, height)
    return max(range(256), key=lambda value: (histogram[value], -value))


def _frame_split(samples: bytes, width: int, height: int) -> int:
    """Return the darker-class maximum of the one-pixel frame.

    Otsu's threshold maximizes between-class variance. Ties keep the lower
    luminance. A frame of one luminance returns that value.
    """
    histogram, count = _frame_histogram(samples, width, height)
    occupied = [value for value, bins in enumerate(histogram) if bins]
    if len(occupied) == 1:
        return occupied[0]
    total = sum(value * bins for value, bins in enumerate(histogram))
    sum_dark = 0
    weight_dark = 0
    best_numerator = 0
    best_denominator = 1
    chosen = occupied[0]
    chosen_set = False
    for threshold in range(256):
        weight_dark += histogram[threshold]
        if weight_dark == 0:
            continue
        weight_bright = count - weight_dark
        if weight_bright == 0:
            break
        sum_dark += threshold * histogram[threshold]
        numerator = sum_dark * weight_bright - (total - sum_dark) * weight_dark
        denominator = weight_dark * weight_bright
        if not chosen_set or (
            numerator * numerator * best_denominator > best_numerator * denominator
        ):
            best_numerator = numerator * numerator
            best_denominator = denominator
            chosen = threshold
            chosen_set = True
    return chosen


def _frame_histogram(samples: bytes, width: int, height: int) -> tuple[list[int], int]:
    """Count each one-pixel frame sample once."""
    histogram = [0] * 256
    count = 0
    for x_coord in range(width):
        histogram[samples[x_coord]] += 1
        count += 1
        if height > 1:
            histogram[samples[(height - 1) * width + x_coord]] += 1
            count += 1
    if height > 2:
        for y_coord in range(1, height - 1):
            histogram[samples[y_coord * width]] += 1
            count += 1
            if width > 1:
                histogram[samples[y_coord * width + width - 1]] += 1
                count += 1
    return histogram, count
