"""Display-side pool loading for the Qt workbench. No Qt import here.

This module is the bridge between the headless use cases and the canvas.
It calls only existing use cases: ``prw.review.load_ranked_joins`` for the
ranked session, ``prw.lossless_tiff.read_lossless_tiff`` and
``prw.pillow_raster.read_pillow_raster`` for the real fragment pixels,
and ``prw.segment.SegmentationLog.segment`` for the
source-pixel outline a calibrated canvas needs to place pixels in
``fragment_local_mm``. It never scores, ranks, or re-orders a join; the
rank order stays ``physical_join_order`` inside the session.

The canvas geometry helpers (``pool_cells``, ``pixel_to_rank_translation``,
``derive_pose``, ``nice_scale_length``) are pure functions of records the
use cases already returned, so the headless console and the tests read
them without a display.

A calibrated rank stores its outlines in ``fragment_local_mm``, whose
origin is the establishing outline's centroid. To draw the real pixels in
that frame the canvas needs the pixel-space polygon, which this module
reads by running the segmentation use case once more per image with the
same parameters the rank used, including an omitted or named
``border_mount_treatment``. In an uncalibrated pixel rank the session's
own polygons are already in ``source_pixels`` and no second pass runs.
"""

from __future__ import annotations

import hashlib
import math
import uuid
from dataclasses import dataclass
from pathlib import Path

from prw.frames import FrameKind, Unit, polygon_centroid
from prw.ingest import MAX_INPUT_BYTES, sniff_media_type
from prw.lossless_tiff import DecodedRaster, TiffDecodeFailure, read_lossless_tiff
from prw.pillow_raster import (
    PillowRaster,
    RasterDecodeFailure,
    read_pillow_raster,
)
from prw.review import RankRequest, ReviewFailure, ReviewSession, load_ranked_joins
from prw.segment import (
    FailedSegmentation,
    SegmentationLog,
    SegmentedOutline,
    pool_project_id,
)

type Point = tuple[float, float]

FRAME_PX: tuple[FrameKind, Unit] = ("source_pixels", "px")
FRAME_MM: tuple[FrameKind, Unit] = ("fragment_local_mm", "mm")


@dataclass(frozen=True, slots=True)
class PoolRaster:
    """One decoded fragment image: the real pixels, one byte per pixel.

    ``samples`` is row-major 8-bit grayscale from the decoder that read the
    source (``lossless_tiff`` for TIFF, ``pillow`` for PNG and JPEG).
    ``source_hash`` is the SHA-256 of the presented bytes, with the
    ``sha256:`` algorithm identifier.
    """

    label: str
    path: Path
    width: int
    height: int
    samples: bytes
    source_hash: str
    decoder_name: str
    decoder_version: str

    def __post_init__(self) -> None:
        if self.width < 1 or self.height < 1:
            raise ValueError("A raster has a positive width and height.")
        if len(self.samples) != self.width * self.height:
            raise ValueError("Raster samples are one byte per pixel.")
        if not self.source_hash.startswith("sha256:"):
            raise ValueError("A source hash carries the sha256: identifier.")


@dataclass(frozen=True, slots=True)
class PixelOutline:
    """One fragment outline in ``source_pixels``, epistemic class interpretation."""

    label: str
    fragment_id: uuid.UUID
    polygon: tuple[Point, ...]

    def __post_init__(self) -> None:
        if len(self.polygon) < 3:
            raise ValueError("A pixel outline has at least three vertices.")


@dataclass(frozen=True, slots=True)
class Cell:
    """Where one fragment sits on the canvas, in rank-frame units.

    The fragment's own rank frame (its polygon, its edges) is translated
    by ``(origin_x, origin_y)`` onto the shared canvas. ``width`` and
    ``height`` are the fragment image extent in rank-frame units.
    """

    label: str
    origin_x: float
    origin_y: float
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class Pose:
    """A rigid pose derived from two corresponding polygons. Class hypothesis."""

    rotation_radians: float
    translation_x: float
    translation_y: float

    def apply(self, point: Point) -> Point:
        cosine = math.cos(self.rotation_radians)
        sine = math.sin(self.rotation_radians)
        x_coord, y_coord = point
        return (
            cosine * x_coord - sine * y_coord + self.translation_x,
            sine * x_coord + cosine * y_coord + self.translation_y,
        )


@dataclass(frozen=True, slots=True)
class WorkbenchLoad:
    """Everything the canvas needs after one off-thread load.

    ``outcome`` is the rank session, or the structured pipeline failure.
    ``frame`` and ``unit`` name the canvas frame: the rank frame on a
    successful rank (``fragment_local_mm`` with a measured scale,
    ``source_pixels`` when calibration is absent), and ``source_pixels``
    when the rank failed, because no rank frame exists then.
    """

    request: RankRequest
    outcome: ReviewSession | ReviewFailure
    rasters: tuple[PoolRaster, ...]
    pixel_outlines: tuple[PixelOutline, ...]
    frame: FrameKind
    unit: Unit
    cells: tuple[Cell, ...]

    @property
    def pixels_per_mm(self) -> float | None:
        """The caller-supplied measured scale, or ``None`` when absent."""
        return self.request.pixels_per_mm

    def raster(self, label: str) -> PoolRaster:
        """The decoded image of one pool label."""
        for raster in self.rasters:
            if raster.label == label:
                return raster
        raise ValueError(f"No pool raster is labeled {label!r}.")

    def cell(self, label: str) -> Cell:
        """The canvas cell of one pool label."""
        for cell in self.cells:
            if cell.label == label:
                return cell
        raise ValueError(f"No pool cell is labeled {label!r}.")

    def pixel_outline(self, label: str) -> PixelOutline:
        """The source-pixel outline of one pool label."""
        for outline in self.pixel_outlines:
            if outline.label == label:
                return outline
        raise ValueError(f"No pixel outline is labeled {label!r}.")


def load_workbench_pool(request: RankRequest) -> WorkbenchLoad:
    """Rank one pool and decode its pixels. Runs off the UI thread.

    Validation errors (a missing path, a BenchmarkLabel join file, a byte
    cap) propagate from ``load_ranked_joins`` as ``ValueError``.
    """
    outcome = load_ranked_joins(request)
    return assemble_workbench_load(request, outcome)


def assemble_workbench_load(
    request: RankRequest,
    outcome: ReviewSession | ReviewFailure,
) -> WorkbenchLoad:
    """Decode pixels for a rank that already finished. Runs off the UI thread.

    The rank itself is ``load_ranked_joins``. A worker process returns that
    outcome and the parent calls this function so pixel bytes stay in the
    GUI process. ``outcome`` is not re-ranked.
    """
    rasters: list[PoolRaster] = []
    presented: dict[str, bytes] = {}
    for image in request.images:
        with image.path.open("rb") as handle:
            payload = handle.read(MAX_INPUT_BYTES + 1)
        if len(payload) > MAX_INPUT_BYTES:
            raise ValueError(
                f"The image path exceeds the {MAX_INPUT_BYTES}-byte input cap."
            )
        media_type = sniff_media_type(payload)
        decoded: DecodedRaster | TiffDecodeFailure | PillowRaster | RasterDecodeFailure
        if media_type == "image/tiff":
            decoded = read_lossless_tiff(payload)
        elif media_type in ("image/png", "image/jpeg"):
            decoded = read_pillow_raster(payload, media_type)
        else:
            raise ValueError(f"{image.path} is not an accepted image.")
        if isinstance(decoded, TiffDecodeFailure | RasterDecodeFailure):
            raise ValueError(f"{image.path} did not decode: {decoded.kind}")
        rasters.append(
            PoolRaster(
                label=image.label,
                path=image.path,
                width=decoded.width,
                height=decoded.height,
                samples=decoded.samples,
                source_hash="sha256:" + hashlib.sha256(payload).hexdigest(),
                decoder_name=decoded.decoder_name,
                decoder_version=decoded.decoder_version,
            )
        )
        presented[image.label] = payload
    pixel_outlines = _pixel_outlines(request, outcome, presented)
    if isinstance(outcome, ReviewSession) and request.pixels_per_mm is not None:
        frame, unit = FRAME_MM
    else:
        # An absent scale ranks in source pixels; a failed rank has no
        # rank frame, and the canvas falls back to the pixels it has.
        frame, unit = FRAME_PX
    cells = pool_cells(tuple(rasters), frame, request.pixels_per_mm)
    return WorkbenchLoad(
        request=request,
        outcome=outcome,
        rasters=tuple(rasters),
        pixel_outlines=pixel_outlines,
        frame=frame,
        unit=unit,
        cells=cells,
    )


def _pixel_outlines(
    request: RankRequest,
    outcome: ReviewSession | ReviewFailure,
    presented: dict[str, bytes],
) -> tuple[PixelOutline, ...]:
    """Source-pixel outlines, in pool order.

    An uncalibrated rank already stores them in ``source_pixels`` on the
    session fragments. A calibrated rank stores millimetre polygons, so
    the segmentation use case runs once more per image with the same
    parameters, including an omitted or named ``border_mount_treatment``.
    The result is deterministic and matches the outline the rank established.
    """
    if not isinstance(outcome, ReviewSession):
        return ()
    if request.pixels_per_mm is None:
        return tuple(
            PixelOutline(
                label=fragment.label,
                fragment_id=fragment.fragment_id,
                polygon=fragment.polygon,
            )
            for fragment in outcome.fragments()
        )
    outlines: list[PixelOutline] = []
    for image in request.images:
        payload = presented[image.label]
        segmented = SegmentationLog().segment(
            payload,
            project_id=pool_project_id(image.label),
            label=image.label,
            foreground_threshold=request.foreground_threshold,
            code_version=request.code_version,
            recorded_at=request.recorded_at,
            border_mount_treatment=request.border_mount_treatment,
        )
        if isinstance(segmented, FailedSegmentation):
            raise ValueError(f"{image.label} did not segment: {segmented.kind}")
        if not isinstance(segmented, SegmentedOutline):
            raise TypeError("Segmentation returned an unknown record.")
        outlines.append(
            PixelOutline(
                label=image.label,
                fragment_id=segmented.fragment.id,
                polygon=segmented.outline.polygon,
            )
        )
    return tuple(outlines)


def world_extent(
    raster: PoolRaster,
    frame: FrameKind,
    pixels_per_mm: float | None,
) -> tuple[float, float]:
    """One image's extent in rank-frame units: pixels, or millimetres."""
    if frame == "fragment_local_mm":
        if pixels_per_mm is None or pixels_per_mm <= 0:
            raise ValueError("A millimetre canvas has a measured scale.")
        return (raster.width / pixels_per_mm, raster.height / pixels_per_mm)
    return (float(raster.width), float(raster.height))


def pool_cells(
    rasters: tuple[PoolRaster, ...],
    frame: FrameKind,
    pixels_per_mm: float | None,
) -> tuple[Cell, ...]:
    """Lay the pool out in a grid of cells, in rank-frame units.

    The layout is deterministic and pool-order preserving. Cells never
    overlap: every cell is as wide and as tall as the largest fragment,
    plus a gap of a quarter of that span.
    """
    if not rasters:
        return ()
    extents = [world_extent(raster, frame, pixels_per_mm) for raster in rasters]
    span = max(max(width, height) for width, height in extents)
    gap = max(span / 4.0, 4.0)
    cell_width = max(width for width, _ in extents) + gap
    cell_height = max(height for _, height in extents) + gap
    columns = max(1, math.ceil(math.sqrt(len(rasters))))
    cells: list[Cell] = []
    for index, raster in enumerate(rasters):
        width, height = extents[index]
        cells.append(
            Cell(
                label=raster.label,
                origin_x=(index % columns) * cell_width,
                origin_y=(index // columns) * cell_height,
                width=width,
                height=height,
            )
        )
    return tuple(cells)


def pixel_to_rank_translation(
    pixel_polygon: tuple[Point, ...],
    pixels_per_mm: float,
) -> Point:
    """The translation that maps ``source_pixels`` into ``fragment_local_mm``.

    ``ScaleLog`` places the frame origin at the establishing outline's
    centroid: a pixel polygon point ``(x, y)`` maps to
    ``((x + 0.5) / pixels_per_mm + t_x, (y + 0.5) / pixels_per_mm + t_y)``
    with ``t`` the negative centroid of the pixel centers, in millimetres.
    """
    if pixels_per_mm <= 0 or not math.isfinite(pixels_per_mm):
        raise ValueError("pixels_per_mm is a positive finite number.")
    centroid_x, centroid_y = polygon_centroid(
        tuple((x + 0.5, y + 0.5) for x, y in pixel_polygon)
    )
    return (-centroid_x / pixels_per_mm, -centroid_y / pixels_per_mm)


def rank_point_of_pixel(
    x: float,
    y: float,
    translation: Point,
    pixels_per_mm: float,
) -> Point:
    """Map one pixel index to rank-frame coordinates in ``fragment_local_mm``."""
    return (
        (x + 0.5) / pixels_per_mm + translation[0],
        (y + 0.5) / pixels_per_mm + translation[1],
    )


def derive_pose(
    source_points: tuple[Point, ...],
    moved_points: tuple[Point, ...],
) -> Pose:
    """Recover the rigid pose between two corresponding polygons.

    ``moved = pose(source)`` exactly for a ``RigidTransform``; every
    correspondence is checked and a non-rigid pair is refused. This reads
    the placement the session already computed; it does not score anything.
    """
    if len(source_points) != len(moved_points) or len(source_points) < 2:
        raise ValueError("A pose needs two corresponding point pairs.")
    base = source_points[0]
    index = next(
        (i for i in range(1, len(source_points)) if source_points[i] != base),
        None,
    )
    if index is None:
        raise ValueError("A pose needs two distinct source points.")
    other = source_points[index]
    moved_base = moved_points[0]
    moved_other = moved_points[index]
    rotation = math.atan2(
        moved_other[1] - moved_base[1], moved_other[0] - moved_base[0]
    ) - math.atan2(other[1] - base[1], other[0] - base[0])
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    translation_x = moved_base[0] - (cosine * base[0] - sine * base[1])
    translation_y = moved_base[1] - (sine * base[0] + cosine * base[1])
    pose = Pose(
        rotation_radians=rotation,
        translation_x=translation_x,
        translation_y=translation_y,
    )
    for source, moved in zip(source_points, moved_points, strict=True):
        applied = pose.apply(source)
        residual = math.hypot(applied[0] - moved[0], applied[1] - moved[1])
        if residual > 1e-6:
            raise ValueError("The moved polygon is not a rigid image of the source.")
    return pose


def nice_scale_length(target: float) -> float:
    """The 1/2/5-times-a-power-of-ten length closest to ``target``.

    The scale bar draws this length in canvas units, so ``200`` returns
    ``200`` and ``150`` returns ``100`` or ``200`` by logarithmic distance
    (``200`` wins: ``log(200/150) < log(150/100)``).
    """
    if not math.isfinite(target) or target <= 0:
        raise ValueError("A scale-bar target is a positive finite length.")
    exponent = math.floor(math.log10(target))
    best = 10.0**exponent
    for mantissa in (1.0, 2.0, 5.0, 10.0):
        candidate = mantissa * 10.0**exponent
        if abs(math.log(candidate / target)) < abs(math.log(best / target)):
            best = candidate
    return best


def scale_bar_text(length: float, unit: Unit) -> str:
    """The scale-bar label: the length in canvas units and the unit name."""
    if unit not in ("px", "mm"):
        raise ValueError("A canvas unit is px or mm.")
    return f"{length:g} {unit}"
