"""Segment one fragment raster into a source-pixel outline.

Stage 3 in ``docs/ALGORITHM.md`` takes a verified source image and can write
a ``FragmentOutlineRevision``. A sample is foreground when it is greater
than or equal to ``foreground_threshold``. The analysis finds 4-connected
foreground components, enclosed background regions, and each candidate's
outer boundary in ``source_pixels``. Vertices start at the topmost, then
leftmost, boundary sample and follow that outer boundary.

One component with a valid outer boundary can produce an outline. No
foreground, several components, an enclosed background region, or a
degenerate boundary produces a failed run under its own id, including
``attempt_id``, and inserts no polygon. The ``segmentation_analysis``
parameter records candidate regions, candidate outlines when tracing
succeeded, preserved damage regions, and boundary errors. It does not
merge components, fill holes, or invent support or ink. A page of several
components does not set ``group_scan``. ``Q-PRD-04`` stays open.

An omitted enclosed-background treatment leaves that mask unchanged. The
treatment ``fill_without_4_interior`` fills an enclosed 4-connected
background component when the component does not contain the radius-1
structuring element: a pixel and its four edge neighbors. The outer
boundary is not dilated, and separate foreground components are not
merged. A component that contains that element stays background, and the
hole check still fails. The default synthetic path omits the parameter.

An omitted border-mount treatment also leaves the threshold mask
unchanged. The treatment ``not_above_frame_split`` reclassifies, as
background, each sample that is 4-connected to the one-pixel image frame
through samples at or below the frame's Otsu split. The split is the
maximum luminance of the darker class, the class that maximizes
between-class variance. A frame of one luminance uses that value. Samples
above the split stop the flood, including where a brighter cutting meets
the image edge. The reclassification runs before the enclosed-background
fill. Neither treatment implies the other. The parameter blob names each
rule only when it is requested. When a treatment changes the mask, the
analysis also records the raw-mask regions and ``treatment_effect`` as
``caller_requested``. Ragged boundaries and frame contact record uncertainty
and review alternatives instead of inventing support.

The treatment ``frame_mode_support`` is a separate mount rule. The ceiling
is the one-pixel frame's modal luminance plus 32. Ties in the mode keep
the lower luminance. Samples at or below that ceiling that are 4-connected
to the frame are mat. A dark sample the flood does not reach stays in
the cutting, including when it is below ``foreground_threshold``. A
foreground component is then
reclassified as mat when its deepest chebyshev distance to background is
at most 1, or when no pixel is farther from the frame than one tenth of
the shorter side. Those two constants are recorded in the parameter blob.
The component check and the hole check are unchanged. A second component
that contains a 3 by 3 block and reaches past that tenth stays a failure.
A dark opening that does not connect to the frame is part of the cutting
under this rule. The omitted path and ``not_above_frame_split`` do not
use these constants.

The algorithm name ``fragment_outline`` and version ``2`` are provenance
labels. They are not a public CLI contract. ``random_seed`` is omitted.
Samples come from ``prw.fixture_tiff`` when the bytes are that writer's
TIFF layout, from ``prw.lossless_tiff`` for other TIFF masters, and from
``prw.pillow_raster`` for PNG and JPEG inputs, dispatched on the media
type that ingest recorded. Unsupported and corrupt inputs return their
structured failure with a provenance envelope whose ``input_failure``
names the ingest or decode stage. A checksum mismatch returns
``IntegrityFailure`` before segmentation and creates no run. No failure
returns an outline.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from prw.fixture_tiff import (
    FixtureSamples,
    read_fixture_tiff,
)
from prw.frames import CoordinateFrame
from prw.identity import ABSENT, content_id
from prw.ingest import (
    IntegrityFailure,
    MediaType,
    UnsupportedMediaType,
    VerifiedBytes,
    ingest_bytes,
)
from prw.lossless_tiff import (
    DECODER_NAME as LOSSLESS_DECODER_NAME,
)
from prw.lossless_tiff import (
    DECODER_VERSION as LOSSLESS_DECODER_VERSION,
)
from prw.lossless_tiff import (
    DecodedRaster,
    TiffDecodeFailure,
    read_lossless_tiff,
)
from prw.outlines import Fragment, FragmentOutlineRevision, OutlineRevisionLog
from prw.pillow_raster import (
    DECODER_NAME as PILLOW_DECODER_NAME,
)
from prw.pillow_raster import (
    DECODER_VERSION as PILLOW_DECODER_VERSION,
)
from prw.pillow_raster import (
    PillowRaster,
    RasterDecodeFailure,
    read_pillow_raster,
)
from prw.provenance import (
    AlgorithmRun,
    ProvenanceEnvelope,
    StatusEvent,
    StatusStream,
    run_id_inputs,
)

ALGORITHM_NAME = "fragment_outline"
ALGORITHM_VERSION = "2"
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


def pool_project_id(label: str) -> uuid.UUID:
    """Project id for one opaque pool label.

    The headless rank command and the review window both use this id, so
    equal physical scores break ties the same way.
    """
    return content_id(["cli-segment", label])


_NEIGHBORS_4 = ((1, 0), (-1, 0), (0, 1), (0, -1))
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


def _require_threshold(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("foreground_threshold is an integer from 0 through 255.")
    if value < 0 or value > 255:
        raise ValueError("foreground_threshold is an integer from 0 through 255.")
    return value


def _require_treatment(value: object) -> str | None:
    if value is None:
        return None
    if value != FILL_WITHOUT_4_INTERIOR:
        raise ValueError(
            "enclosed_background_treatment is fill_without_4_interior, or omitted."
        )
    return FILL_WITHOUT_4_INTERIOR


def _require_mount(value: object) -> str | None:
    if value is None:
        return None
    if value not in {NOT_ABOVE_FRAME_SPLIT, FRAME_MODE_SUPPORT}:
        raise ValueError(
            "border_mount_treatment is not_above_frame_split or "
            "frame_mode_support, or omitted."
        )
    return value


def _mask(samples: bytes, threshold: int) -> bytearray:
    return bytearray(1 if sample >= threshold else 0 for sample in samples)


def _prepared_mask(
    samples: bytes,
    width: int,
    height: int,
    threshold: int,
    treatment: str | None,
    mount: str | None,
) -> bytearray:
    mask = _mask(samples, threshold)
    if mount == NOT_ABOVE_FRAME_SPLIT:
        _clear_border_mount(samples, mask, width, height)
    elif mount == FRAME_MODE_SUPPORT:
        _apply_frame_mode_support(samples, mask, width, height)
    if treatment == FILL_WITHOUT_4_INTERIOR:
        _fill_enclosed_without_4_interior(mask, width, height)
    return mask


def _apply_frame_mode_support(
    samples: bytes, mask: bytearray, width: int, height: int
) -> None:
    """Clear the border-connected mat and the residue it leaves behind.

    The ceiling is the frame mode plus ``_MAT_MODE_OFFSET``. Dark pigment
    that the flood does not reach stays foreground. A component that is
    only a speckle, or that never leaves the outer tenth of the shorter
    side, is mat. The outer boundary is not dilated.
    """
    mode = _frame_mode(samples, width, height)
    ceiling = min(255, mode + _MAT_MODE_OFFSET)
    reached = _reached_at_ceiling(samples, width, height, ceiling)
    for index, value in enumerate(reached):
        if value:
            mask[index] = 0
        elif samples[index] <= ceiling:
            # The flood did not reach this dark sample, so it is cutting
            # rather than mount, including when it is below the threshold.
            mask[index] = 1
    _drop_mat_residue(mask, width, height)


def _frame_mode(samples: bytes, width: int, height: int) -> int:
    """Return the most common one-pixel frame luminance.

    Ties keep the lower luminance. A frame of one luminance returns that
    value.
    """
    histogram, _count = _frame_histogram(samples, width, height)
    return max(range(256), key=lambda value: (histogram[value], -value))


def _reached_at_ceiling(
    samples: bytes, width: int, height: int, ceiling: int
) -> bytearray:
    """Mark samples 4-connected to the frame at or below ``ceiling``."""
    seen = bytearray(width * height)
    stack: list[int] = []
    for x_coord in range(width):
        stack.append(x_coord)
        if height > 1:
            stack.append((height - 1) * width + x_coord)
    if height > 2:
        for y_coord in range(1, height - 1):
            stack.append(y_coord * width)
            if width > 1:
                stack.append(y_coord * width + width - 1)
    while stack:
        current = stack.pop()
        if seen[current] or samples[current] > ceiling:
            continue
        seen[current] = 1
        x_coord = current % width
        y_coord = current // width
        for dx_coord, dy_coord in _NEIGHBORS_4:
            next_x = x_coord + dx_coord
            next_y = y_coord + dy_coord
            if next_x < 0 or next_y < 0 or next_x >= width or next_y >= height:
                continue
            next_index = next_y * width + next_x
            if samples[next_index] <= ceiling and not seen[next_index]:
                stack.append(next_index)
    return seen


def _drop_mat_residue(mask: bytearray, width: int, height: int) -> None:
    """Reclassify speckle and frame-hugging foreground as mat.

    A kept component has some pixel whose chebyshev distance to background
    is greater than ``_SUPPORT_INRADIUS`` and some pixel farther from the
    frame than ``min(width, height) // _FRAME_INSET_DIVISOR``.
    """
    limit = min(width, height) // _FRAME_INSET_DIVISOR
    distance = _chebyshev_to_background(mask, width, height)
    seen = bytearray(width * height)
    for index, value in enumerate(mask):
        if value == 0 or seen[index]:
            continue
        component = _flood_foreground(mask, seen, width, height, index)
        peak = 0
        max_inset = 0
        for item in component:
            if distance[item] > peak:
                peak = distance[item]
            x_coord = item % width
            y_coord = item // width
            inset = min(x_coord, y_coord, width - 1 - x_coord, height - 1 - y_coord)
            if inset > max_inset:
                max_inset = inset
        if peak > _SUPPORT_INRADIUS and max_inset > limit:
            continue
        for item in component:
            mask[item] = 0


def _flood_foreground(
    mask: bytearray,
    seen: bytearray,
    width: int,
    height: int,
    start: int,
) -> list[int]:
    component = [start]
    seen[start] = 1
    stack = [start]
    while stack:
        current = stack.pop()
        x_coord = current % width
        y_coord = current // width
        for dx_coord, dy_coord in _NEIGHBORS_4:
            next_x = x_coord + dx_coord
            next_y = y_coord + dy_coord
            if next_x < 0 or next_y < 0 or next_x >= width or next_y >= height:
                continue
            next_index = next_y * width + next_x
            if mask[next_index] and not seen[next_index]:
                seen[next_index] = 1
                component.append(next_index)
                stack.append(next_index)
    return component


def _chebyshev_to_background(mask: bytearray, width: int, height: int) -> list[int]:
    """Chebyshev distance to the nearest background sample.

    A background sample has distance 0. A foreground sample with no
    background in the raster keeps a distance larger than the inradius
    test.
    """
    unreachable = width + height + 1
    distance = [
        0 if mask[index] == 0 else unreachable for index in range(width * height)
    ]
    for y_coord in range(height):
        row = y_coord * width
        for x_coord in range(width):
            index = row + x_coord
            value = distance[index]
            if x_coord:
                value = min(value, distance[index - 1] + 1)
            if y_coord:
                value = min(value, distance[index - width] + 1)
                if x_coord:
                    value = min(value, distance[index - width - 1] + 1)
                if x_coord + 1 < width:
                    value = min(value, distance[index - width + 1] + 1)
            distance[index] = value
    for y_coord in range(height - 1, -1, -1):
        row = y_coord * width
        for x_coord in range(width - 1, -1, -1):
            index = row + x_coord
            value = distance[index]
            if x_coord + 1 < width:
                value = min(value, distance[index + 1] + 1)
            if y_coord + 1 < height:
                value = min(value, distance[index + width] + 1)
                if x_coord:
                    value = min(value, distance[index + width - 1] + 1)
                if x_coord + 1 < width:
                    value = min(value, distance[index + width + 1] + 1)
            distance[index] = value
    return distance


def _clear_border_mount(
    samples: bytes, mask: bytearray, width: int, height: int
) -> None:
    """Reclassify the border-connected darker side of the frame split.

    The ceiling is the frame's Otsu split. It is not a caller-chosen
    constant. The outer boundary is not dilated. A brighter sample stops
    the flood, so a cutting that meets the image edge keeps that contact.
    """
    ceiling = _frame_split(samples, width, height)
    seen = bytearray(width * height)
    stack: list[int] = []
    for x_coord in range(width):
        stack.append(x_coord)
        if height > 1:
            stack.append((height - 1) * width + x_coord)
    if height > 2:
        for y_coord in range(1, height - 1):
            stack.append(y_coord * width)
            if width > 1:
                stack.append(y_coord * width + width - 1)
    while stack:
        current = stack.pop()
        if seen[current] or samples[current] > ceiling:
            continue
        seen[current] = 1
        mask[current] = 0
        x_coord = current % width
        y_coord = current // width
        for dx_coord, dy_coord in _NEIGHBORS_4:
            next_x = x_coord + dx_coord
            next_y = y_coord + dy_coord
            if next_x < 0 or next_y < 0 or next_x >= width or next_y >= height:
                continue
            next_index = next_y * width + next_x
            if samples[next_index] <= ceiling and not seen[next_index]:
                stack.append(next_index)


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


def _fill_enclosed_without_4_interior(mask: bytearray, width: int, height: int) -> None:
    """Fill enclosed background that does not contain a 4-interior pixel.

    Border-connected background stays background. A filled component is
    one that a 4-connected radius-1 structuring element does not fit
    inside. The outer foreground boundary is not expanded.
    """
    seen = bytearray(width * height)
    stack: list[int] = []
    for x_coord in range(width):
        for y_coord in (0, height - 1):
            index = y_coord * width + x_coord
            if mask[index] == 0:
                stack.append(index)
    for y_coord in range(height):
        for x_coord in (0, width - 1):
            index = y_coord * width + x_coord
            if mask[index] == 0:
                stack.append(index)
    while stack:
        current = stack.pop()
        if seen[current] or mask[current]:
            continue
        seen[current] = 1
        x_coord = current % width
        y_coord = current // width
        for dx_coord, dy_coord in _NEIGHBORS_4:
            next_x = x_coord + dx_coord
            next_y = y_coord + dy_coord
            if next_x < 0 or next_y < 0 or next_x >= width or next_y >= height:
                continue
            next_index = next_y * width + next_x
            if mask[next_index] == 0 and not seen[next_index]:
                stack.append(next_index)
    for index, value in enumerate(mask):
        if value != 0 or seen[index]:
            continue
        component = _flood_background(mask, seen, width, height, index)
        if not _has_4_interior(component, width):
            for item in component:
                mask[item] = 1


def _flood_background(
    mask: bytearray,
    seen: bytearray,
    width: int,
    height: int,
    start: int,
) -> list[int]:
    component = [start]
    seen[start] = 1
    stack = [start]
    while stack:
        current = stack.pop()
        x_coord = current % width
        y_coord = current // width
        for dx_coord, dy_coord in _NEIGHBORS_4:
            next_x = x_coord + dx_coord
            next_y = y_coord + dy_coord
            if next_x < 0 or next_y < 0 or next_x >= width or next_y >= height:
                continue
            next_index = next_y * width + next_x
            if mask[next_index] == 0 and not seen[next_index]:
                seen[next_index] = 1
                component.append(next_index)
                stack.append(next_index)
    return component


def _has_4_interior(component: list[int], width: int) -> bool:
    """Return whether any sample has its four edge neighbors in the component."""
    members = set(component)
    for index in component:
        x_coord = index % width
        if x_coord == 0 or x_coord == width - 1:
            continue
        if (
            index - width in members
            and index + width in members
            and index - 1 in members
            and index + 1 in members
        ):
            return True
    return False


def _on_mask(
    mask: bytearray, width: int, height: int, x_coord: int, y_coord: int
) -> bool:
    return (
        0 <= x_coord < width
        and 0 <= y_coord < height
        and mask[y_coord * width + x_coord] == 1
    )


def _outer_boundary(
    mask: bytearray, width: int, height: int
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
    boundary = _moore_boundary(mask, width, height, start)
    corners = _direction_changes(boundary)
    if len(corners) < 3 or corners[0] != start:
        return None
    return corners


def _moore_boundary(
    mask: bytearray,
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


type _Region = tuple[int, ...]
type _PixelOutline = tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class _MaskAnalysis:
    """Connected regions and trace results for one mask.

    This is analysis metadata, not a stored fragment or a new evidence
    entity. Candidate outlines stay in the failed run's parameter blob when
    a single stored polygon would hide damage.
    """

    components: tuple[_Region, ...]
    enclosed_background: tuple[_Region, ...]
    outlines: tuple[_PixelOutline | None, ...]
    boundary_errors: tuple[str | None, ...]


def _touches_frame(region: _Region, width: int, height: int) -> bool:
    for index in region:
        x_coord = index % width
        y_coord = index // width
        if (
            x_coord == 0
            or y_coord == 0
            or x_coord == width - 1
            or y_coord == height - 1
        ):
            return True
    return False


def _connected_regions(
    mask: bytearray, width: int, height: int, value: int
) -> tuple[_Region, ...]:
    """Return every 4-connected region of ``value`` in scan order."""
    seen = bytearray(width * height)
    regions: list[_Region] = []
    for start, sample in enumerate(mask):
        if sample != value or seen[start]:
            continue
        seen[start] = 1
        stack = [start]
        region: list[int] = []
        while stack:
            current = stack.pop()
            region.append(current)
            x_coord = current % width
            y_coord = current // width
            for dx_coord, dy_coord in _NEIGHBORS_4:
                next_x = x_coord + dx_coord
                next_y = y_coord + dy_coord
                if next_x < 0 or next_y < 0 or next_x >= width or next_y >= height:
                    continue
                next_index = next_y * width + next_x
                if mask[next_index] == value and not seen[next_index]:
                    seen[next_index] = 1
                    stack.append(next_index)
        regions.append(tuple(region))
    return tuple(regions)


def _analyse_mask(mask: bytearray, width: int, height: int) -> _MaskAnalysis:
    """Enumerate components, enclosed background, and candidate traces."""
    components = _connected_regions(mask, width, height, 1)
    background = _connected_regions(mask, width, height, 0)
    enclosed = tuple(
        region for region in background if not _touches_frame(region, width, height)
    )
    isolated = bytearray(width * height)
    outlines: list[_PixelOutline | None] = []
    errors: list[str | None] = []
    for region in components:
        for index in region:
            isolated[index] = 1
        try:
            outline = _outer_boundary(isolated, width, height)
            error = None
        except RuntimeError as exc:
            # The trace failure is recorded in the structured result. It is
            # not converted into an empty successful segmentation.
            outline = None
            error = str(exc)
        outlines.append(outline)
        errors.append(error)
        for index in region:
            isolated[index] = 0
    return _MaskAnalysis(
        components=components,
        enclosed_background=enclosed,
        outlines=tuple(outlines),
        boundary_errors=tuple(errors),
    )


def _region_details(
    index: int,
    region: _Region,
    width: int,
    height: int,
    *,
    role: str,
    outline: _PixelOutline | None = None,
    error: str | None = None,
) -> dict[str, object]:
    xs = [item % width for item in region]
    ys = [item // width for item in region]
    details: dict[str, object] = {
        "region_index": index,
        "role": role,
        "area_px": len(region),
        "bounds_px": [min(xs), min(ys), max(xs), max(ys)],
        "touches_frame": _touches_frame(region, width, height),
    }
    if outline is not None:
        details["candidate_outline_px"] = outline
    if error is not None:
        details["boundary_error"] = error
    return details


def _analysis_details(
    analysis: _MaskAnalysis,
    width: int,
    height: int,
    kind: SegmentationFailureKind | None,
) -> dict[str, object]:
    """Return reviewable regions without creating stored outline rows."""
    details: dict[str, object] = {
        "status": (
            "analysed"
            if kind is None
            else "partial"
            if analysis.components
            else "failed"
        ),
        "component_count": len(analysis.components),
        "candidate_regions": [
            _region_details(
                index,
                region,
                width,
                height,
                role="candidate_fragment_region",
                outline=analysis.outlines[index],
                error=analysis.boundary_errors[index],
            )
            for index, region in enumerate(analysis.components)
        ],
        "enclosed_background_regions": [
            _region_details(
                index,
                region,
                width,
                height,
                role="preserved_damage_region",
            )
            for index, region in enumerate(analysis.enclosed_background)
        ],
        "damage_preserved": True,
        "invented_support": False,
        "invented_ink": False,
        "alternatives": ["human_review", "caller_selected_reprocessing"],
    }
    if kind is not None:
        details["failure_kind"] = kind
    return details


def _success_details(
    analysis: _MaskAnalysis, width: int, height: int
) -> dict[str, object]:
    """Record uncertainty when a candidate touches damage or the frame."""
    if len(analysis.components) != 1:
        return {}
    outline = analysis.outlines[0]
    if outline is None:
        return {}
    region = analysis.components[0]
    uncertainty: dict[str, object] = {}
    alternatives: list[str] = []
    if len(outline) > 4:
        uncertainty["boundary_uncertainty_px"] = 1.0
        alternatives.append("human_outline_correction")
    if _touches_frame(region, width, height):
        uncertainty["frame_contact"] = "support_boundary_not_observed"
        alternatives.append("explicit_border_mount_treatment")
    if not uncertainty:
        return {}
    uncertainty["alternatives"] = alternatives
    return {"uncertainty": uncertainty}


def _combined_details(
    prepared: _MaskAnalysis,
    raw: _MaskAnalysis,
    width: int,
    height: int,
    kind: SegmentationFailureKind | None,
    *,
    treatment_changed: bool,
) -> dict[str, object]:
    details = (
        _analysis_details(prepared, width, height, kind)
        if kind is not None
        else _success_details(prepared, width, height)
    )
    if treatment_changed:
        details["source_mask_before_treatment"] = _analysis_details(
            raw, width, height, None
        )
        details["treatment_effect"] = "caller_requested"
    return details


def _parameters(
    threshold: int, treatment: str | None, mount: str | None
) -> dict[str, object]:
    parameters: dict[str, object] = {"foreground_threshold": threshold}
    if mount is not None:
        parameters["border_mount_treatment"] = mount
    if mount == FRAME_MODE_SUPPORT:
        parameters["frame_inset_divisor"] = _FRAME_INSET_DIVISOR
        parameters["mat_mode_offset"] = _MAT_MODE_OFFSET
        parameters["support_inradius"] = _SUPPORT_INRADIUS
    if treatment is not None:
        parameters["enclosed_background_treatment"] = treatment
    return parameters


def _envelope(
    content_hash: str,
    threshold: int,
    treatment: str | None,
    mount: str | None,
    code_version: str,
    decoder_name: str,
    decoder_version: str,
    details: dict[str, object] | None = None,
) -> ProvenanceEnvelope:
    parameters = _parameters(threshold, treatment, mount)
    if details:
        parameters["segmentation_analysis"] = details
    return ProvenanceEnvelope.create(
        source_hashes=(content_hash,),
        parameters=parameters,
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
    )


@dataclass(frozen=True, slots=True)
class SegmentedOutline:
    """One completed segmentation. The outline is an interpretation."""

    run: AlgorithmRun
    fragment: Fragment
    frame: CoordinateFrame
    outline: FragmentOutlineRevision
    proposed: StatusEvent

    def __post_init__(self) -> None:
        if self.run.status != "completed" or self.run.attempt_id is not None:
            raise ValueError("A completed outline run has no attempt_id.")
        if self.outline.run_id != self.run.id:
            raise ValueError("The outline run_id is the completed run.")
        if self.outline.epistemic_class != "interpretation":
            raise ValueError("A segmented outline's epistemic class is interpretation.")
        if self.outline.producer != "machine":
            raise ValueError("A segmented outline has producer machine.")
        if self.frame.kind != "source_pixels":
            raise ValueError("The segmented outline is in source_pixels.")
        if self.outline.frame_id != self.frame.id:
            raise ValueError("The outline cites its source_pixels frame.")
        proposed_on_outline = (
            self.proposed.status == "proposed"
            and self.proposed.target_id == self.outline.id
        )
        if not proposed_on_outline:
            raise ValueError("Insert appends proposed on the outline.")
        if self.run.join_ids or self.run.assembly_ids or self.run.reading_ids:
            raise ValueError("This run does not record joins, assemblies, or readings.")
        if self.run.line_ids or self.run.line_order_ids:
            raise ValueError("This run does not record text lines.")


@dataclass(frozen=True, slots=True)
class FailedSegmentation:
    """A failed run with no outline.

    This is not an empty success. ``run.attempt_id`` is set, and the run id
    is not the id a later completed run of the same inputs would take.
    """

    run: AlgorithmRun
    kind: SegmentationFailureKind

    def __post_init__(self) -> None:
        if self.run.status != "failed" or self.run.attempt_id is None:
            raise ValueError(
                "A failed segmentation stores a failed run and attempt_id."
            )
        if self.kind not in {
            "no_foreground",
            "multiple_components",
            "hole",
            "degenerate_boundary",
        }:
            raise ValueError(
                "A segmentation failure is no foreground, multiple components, "
                "a hole, or a boundary that is not a polygon."
            )
        completed = content_id(run_id_inputs(self.run.provenance, "completed", None))
        if self.run.id == completed:
            raise ValueError(
                "A failed run id is not the completed id of the same inputs."
            )


@dataclass(frozen=True, slots=True)
class _ProvenancedDecodeFailure(TiffDecodeFailure):
    """A decode refusal with the segmentation boundary's provenance."""

    provenance: ProvenanceEnvelope

    def __post_init__(self) -> None:
        TiffDecodeFailure.__post_init__(self)
        if not isinstance(self.provenance, ProvenanceEnvelope):
            raise TypeError("A decode failure cites its provenance envelope.")


@dataclass(frozen=True, slots=True)
class _ProvenancedRasterDecodeFailure(RasterDecodeFailure):
    """A PNG or JPEG decode refusal with the boundary's provenance."""

    provenance: ProvenanceEnvelope

    def __post_init__(self) -> None:
        RasterDecodeFailure.__post_init__(self)
        if not isinstance(self.provenance, ProvenanceEnvelope):
            raise TypeError("A decode failure cites its provenance envelope.")


@dataclass(frozen=True, slots=True)
class _ProvenancedUnsupportedMediaType(UnsupportedMediaType):
    """An unsupported input with its presented hash and full envelope."""

    provenance: ProvenanceEnvelope

    def __post_init__(self) -> None:
        UnsupportedMediaType.__post_init__(self)
        if not isinstance(self.provenance, ProvenanceEnvelope):
            raise TypeError("An unsupported input cites its provenance envelope.")


def _input_envelope(
    content_hash: str,
    threshold: int,
    treatment: str | None,
    mount: str | None,
    code_version: str,
    decoder_name: str,
    decoder_version: str,
    *,
    stage: str,
    kind: str,
) -> ProvenanceEnvelope:
    return _envelope(
        content_hash,
        threshold,
        treatment,
        mount,
        code_version,
        decoder_name,
        decoder_version,
        {
            "input_failure": {"stage": stage, "kind": kind},
            "damage_preserved": True,
            "invented_support": False,
            "invented_ink": False,
        },
    )


def _provenanced_input_failure(
    result: UnsupportedMediaType | TiffDecodeFailure | RasterDecodeFailure,
    *,
    content_hash: str,
    threshold: int,
    treatment: str | None,
    mount: str | None,
    code_version: str,
) -> UnsupportedMediaType | TiffDecodeFailure | RasterDecodeFailure:
    if isinstance(result, TiffDecodeFailure):
        envelope = _input_envelope(
            content_hash,
            threshold,
            treatment,
            mount,
            code_version,
            LOSSLESS_DECODER_NAME,
            LOSSLESS_DECODER_VERSION,
            stage="decode",
            kind=result.kind,
        )
        return _ProvenancedDecodeFailure(kind=result.kind, provenance=envelope)
    if isinstance(result, RasterDecodeFailure):
        envelope = _input_envelope(
            content_hash,
            threshold,
            treatment,
            mount,
            code_version,
            PILLOW_DECODER_NAME,
            PILLOW_DECODER_VERSION,
            stage="decode",
            kind=result.kind,
        )
        return _ProvenancedRasterDecodeFailure(kind=result.kind, provenance=envelope)
    envelope = _input_envelope(
        content_hash,
        threshold,
        treatment,
        mount,
        code_version,
        ABSENT,
        ABSENT,
        stage="ingest",
        kind="unsupported_media_type",
    )
    return _ProvenancedUnsupportedMediaType(
        presented_hash=result.presented_hash,
        byte_length=result.byte_length,
        provenance=envelope,
    )


SegmentResult = (
    IntegrityFailure
    | UnsupportedMediaType
    | TiffDecodeFailure
    | RasterDecodeFailure
    | FailedSegmentation
    | SegmentedOutline
)

type _Raster = FixtureSamples | DecodedRaster | PillowRaster


class SegmentationLog:
    """In-memory runs and the outlines those completed runs inserted.

    A repeated completed segmentation returns the stored row and does not
    insert another. ``AlgorithmRun`` has no ``outline_ids``. The outline's
    ``run_id`` groups it with the run.
    """

    def __init__(self) -> None:
        self._runs: list[AlgorithmRun] = []
        self._completed: dict[uuid.UUID, SegmentedOutline] = {}
        self._outlines = OutlineRevisionLog()
        self._status = StatusStream()

    @property
    def runs(self) -> tuple[AlgorithmRun, ...]:
        return tuple(self._runs)

    @property
    def outlines(self) -> tuple[FragmentOutlineRevision, ...]:
        return self._outlines.rows

    def segment(
        self,
        presented: bytes | bytearray,
        *,
        project_id: uuid.UUID,
        label: str,
        foreground_threshold: int,
        code_version: str,
        recorded_at: str,
        expected_hash: str | None = None,
        enclosed_background_treatment: str | None = None,
        border_mount_treatment: str | None = None,
    ) -> SegmentResult:
        """Segment ``presented`` or return the existing ingest or layout failure.

        ``presented`` is not modified. The fragment label is the caller's
        opaque label. This method does not read a manifest or ``benchmarks/``.
        """
        if not isinstance(presented, bytes | bytearray):
            raise TypeError("Segmentation reads caller-supplied bytes.")
        threshold = _require_threshold(foreground_threshold)
        treatment = _require_treatment(enclosed_background_treatment)
        mount = _require_mount(border_mount_treatment)
        ingested = ingest_bytes(presented, expected_hash=expected_hash)
        if isinstance(ingested, IntegrityFailure):
            return ingested
        if not isinstance(ingested, VerifiedBytes):
            return _provenanced_input_failure(
                ingested,
                content_hash=ingested.presented_hash,
                threshold=threshold,
                treatment=treatment,
                mount=mount,
                code_version=code_version,
            )
        raster = _read_raster(presented, ingested.media_type)
        if not isinstance(raster, FixtureSamples | DecodedRaster | PillowRaster):
            return _provenanced_input_failure(
                raster,
                content_hash=ingested.content_hash,
                threshold=threshold,
                treatment=treatment,
                mount=mount,
                code_version=code_version,
            )
        raw_mask = _mask(raster.samples, threshold)
        prepared_mask = _prepared_mask(
            raster.samples,
            raster.width,
            raster.height,
            threshold,
            treatment,
            mount,
        )
        treatment_changed = raw_mask != prepared_mask
        raw_analysis = _analyse_mask(raw_mask, raster.width, raster.height)
        prepared_analysis = (
            _analyse_mask(prepared_mask, raster.width, raster.height)
            if treatment_changed
            else raw_analysis
        )
        kind = _failure_kind_from_analysis(prepared_analysis)
        details = _combined_details(
            prepared_analysis,
            raw_analysis,
            raster.width,
            raster.height,
            kind,
            treatment_changed=treatment_changed,
        )
        envelope = _envelope(
            ingested.content_hash,
            threshold,
            treatment,
            mount,
            code_version,
            raster.decoder_name,
            raster.decoder_version,
            details or None,
        )
        completed_id = content_id(run_id_inputs(envelope, "completed", None))
        stored = self._completed.get(completed_id)
        if stored is not None:
            return stored
        if kind is not None:
            return self._fail(envelope, recorded_at, kind)
        corners = prepared_analysis.outlines[0]
        if corners is None:
            raise RuntimeError("A completed mask analysis has no candidate outline.")
        return self._succeed(
            envelope,
            corners,
            project_id=project_id,
            label=label,
            source_id=ingested.id,
            recorded_at=recorded_at,
        )

    def _fail(
        self,
        envelope: ProvenanceEnvelope,
        recorded_at: str,
        kind: SegmentationFailureKind,
    ) -> FailedSegmentation:
        run = AlgorithmRun.create(envelope, status="failed", started_at=recorded_at)
        self._runs.append(run)
        return FailedSegmentation(run=run, kind=kind)

    def _succeed(
        self,
        envelope: ProvenanceEnvelope,
        corners: _PixelOutline,
        *,
        project_id: uuid.UUID,
        label: str,
        source_id: uuid.UUID,
        recorded_at: str,
    ) -> SegmentedOutline:
        run = AlgorithmRun.create(envelope, status="completed", started_at=recorded_at)
        fragment = Fragment.create(project_id=project_id, label=label)
        frame = CoordinateFrame.source_pixels(owner_id=source_id)
        outline = FragmentOutlineRevision.create(
            fragment_id=fragment.id,
            frame_id=frame.id,
            polygon=corners,
            run_id=run.id,
            provenance_id=envelope.id,
        )
        proposed = self._outlines.insert(
            self._status,
            outline,
            recorded_at=recorded_at,
            actor=str(run.id),
        )
        self._runs.append(run)
        result = SegmentedOutline(
            run=run,
            fragment=fragment,
            frame=frame,
            outline=outline,
            proposed=proposed,
        )
        self._completed[run.id] = result
        return result


def _read_raster(
    presented: bytes | bytearray, media_type: MediaType
) -> _Raster | TiffDecodeFailure | RasterDecodeFailure:
    """Read the raster with the decoder the ingested media type names.

    A TIFF keeps the fixture-then-lossless path, byte-identical to the
    pre-PNG behavior. PNG and JPEG are read by ``prw.pillow_raster``.
    """
    if media_type == "image/tiff":
        fixture = read_fixture_tiff(presented)
        if isinstance(fixture, FixtureSamples):
            return fixture
        return read_lossless_tiff(presented)
    return read_pillow_raster(presented, media_type)


def _failure_kind_from_analysis(
    analysis: _MaskAnalysis,
) -> SegmentationFailureKind | None:
    if not analysis.components:
        return "no_foreground"
    if len(analysis.components) != 1:
        return "multiple_components"
    if analysis.enclosed_background:
        return "hole"
    if analysis.outlines[0] is None:
        return "degenerate_boundary"
    return None
