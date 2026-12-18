"""Frozen synthetic page of lines and one fragment cut from it.

This generator is separate from ``synthetic_tear`` version ``1`` and from
``synthetic_line_fixture`` version ``1``. It writes once, outside the
project evidence database, into two directories the caller supplies. The
same call writes the same bytes. It uses no randomness, so the provenance
envelope omits ``random_seed``.

The images are uncompressed grayscale TIFFs. They are not manuscript
scans. Ground truth is ``kind: line_geometry`` in the BenchmarkLabel
store: a baseline polyline and a region polygon in ``fragment_local_mm``.
The rows have no transcription and no order index. ``fragment_outline.json``
beside the images is the outline detection reads. It is not a label row.

``fragment_local_mm`` follows ``docs/adr/0011-frame-conventions.md``. The
strokes are built in ``page_global_mm`` and then the establishing
outline's centroid is subtracted. A TIFF resolution tag is not the scale.
The caller-supplied measurement is ``pixels_per_mm`` and its uncertainty,
recorded in the parameter blob. This module does not detect lines and
does not read a project database.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prw.fixture_tiff import (
    DECODER_NAME,
    DECODER_VERSION,
    write_fixture_tiff,
)
from prw.frames import polygon_centroid
from prw.identity import (
    ABSENT,
    canonical_json_bytes,
    content_id,
    hash_value,
    write_new_file,
)
from prw.provenance import ProvenanceEnvelope
from prw.synthetic_tear import require_fixture_destination

ALGORITHM_NAME = "synthetic_line_geometry"
ALGORITHM_VERSION = "1"
PAGE_WIDTH_MM = 40.0
PAGE_HEIGHT_MM = 24.0
PIXELS_PER_MM = 4.0
MILLIMETRES_PER_PIXEL = 0.25
SCALE_UNCERTAINTY = 0.25
LINE_COUNT = 3
STROKE_WIDTH_MM = 1.5
_STROKE_HALF_MM = STROKE_WIDTH_MM / 2.0
_FRAGMENT_X0 = 4.0
_FRAGMENT_Y0 = 3.0
_FRAGMENT_X1 = 36.0
_FRAGMENT_Y1 = 21.0
_LINE_X0 = 8.0
_LINE_X1 = 32.0
_LINE_Y = (7.0, 12.0, 17.0)
_PAGE_NAME = "page.tif"
_FRAGMENT_NAME = "fragment.tif"
_OUTLINE_NAME = "fragment_outline.json"
_FORBIDDEN_PARTS = frozenset({"data", "scans", "real_data"})

type Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class LineGeometryImage:
    """One TIFF named in the image manifest."""

    role: str
    name: str
    content_hash: str
    byte_length: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class FragmentOutlineFile:
    """The outline detection reads. It is not a BenchmarkLabel."""

    fragment_id: uuid.UUID
    outline_revision_id: uuid.UUID
    polygon: tuple[Point, ...]
    pixels_per_mm: float
    uncertainty: float
    image_name: str


@dataclass(frozen=True, slots=True)
class LineGeometryFixture:
    """Images, labels, and the generator envelope."""

    envelope: ProvenanceEnvelope
    images: tuple[LineGeometryImage, ...]
    outline: FragmentOutlineFile
    label_ids: tuple[uuid.UUID, ...]


def generator_parameters() -> dict[str, Any]:
    """Parameter blob for one deterministic write of this fixture."""
    return {
        "line_count": LINE_COUNT,
        "millimetres_per_pixel": MILLIMETRES_PER_PIXEL,
        "page_height_mm": PAGE_HEIGHT_MM,
        "page_width_mm": PAGE_WIDTH_MM,
        "pixels_per_mm": PIXELS_PER_MM,
        "stroke_width_mm": STROKE_WIDTH_MM,
        "uncertainty": SCALE_UNCERTAINTY,
    }


def generate_line_geometry(
    benchmarks_dir: Path,
    *,
    images_dir: Path,
    code_version: str,
) -> LineGeometryFixture:
    """Write the page, the fragment, and the ``line_geometry`` labels once.

    A destination that already holds ``labels.json`` or an image from this
    fixture is refused. The function does not read ``data/``, ``scans/``,
    ``real_data/``, or a TIFF it did not just write.
    """
    _require_code_version(code_version)
    benchmarks = _destination(benchmarks_dir)
    images = _destination(images_dir)
    if benchmarks.resolve() == images.resolve():
        raise ValueError(
            "Line images and the BenchmarkLabel store are different directories."
        )
    if len(_LINE_Y) != LINE_COUNT:
        raise ValueError("The frozen fixture has three lines.")
    page_width = _page_pixels(PAGE_WIDTH_MM)
    page_height = _page_pixels(PAGE_HEIGHT_MM)
    page_polygon = _fragment_polygon()
    centroid = polygon_centroid(page_polygon)
    local_polygon = _subtract(page_polygon, centroid)
    fragment_id = content_id(
        {
            "kind": "line_geometry_fragment",
            "local_polygon": local_polygon,
            "page_centroid": centroid,
        }
    )
    outline_revision_id = content_id(
        {"kind": "line_geometry_outline", "local_polygon": local_polygon}
    )
    labels = tuple(
        _label_row(
            fragment_id=fragment_id,
            outline_revision_id=outline_revision_id,
            centroid=centroid,
            y_mm=y_mm,
        )
        for y_mm in _LINE_Y
    )
    page_samples = _page_samples(page_width, page_height)
    crop = _crop_bounds(page_width, page_height)
    fragment_samples, fragment_width, fragment_height = _crop_samples(
        page_samples, page_width, crop
    )
    outline_polygon = _crop_outline(crop)
    _require_absent(benchmarks, images)
    page_payload = write_fixture_tiff(page_width, page_height, page_samples)
    fragment_payload = write_fixture_tiff(
        fragment_width, fragment_height, fragment_samples
    )
    image_rows = (
        _image_record("page", _PAGE_NAME, page_payload, page_width, page_height),
        _image_record(
            "fragment",
            _FRAGMENT_NAME,
            fragment_payload,
            fragment_width,
            fragment_height,
        ),
    )
    outline = FragmentOutlineFile(
        fragment_id=fragment_id,
        outline_revision_id=outline_revision_id,
        polygon=outline_polygon,
        pixels_per_mm=PIXELS_PER_MM,
        uncertainty=SCALE_UNCERTAINTY,
        image_name=_FRAGMENT_NAME,
    )
    envelope = ProvenanceEnvelope.create(
        source_hashes=(),
        parameters=generator_parameters(),
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=DECODER_NAME,
        decoder_version=DECODER_VERSION,
        model_hash=ABSENT,
    )
    images.mkdir(parents=True, exist_ok=True)
    benchmarks.mkdir(parents=True, exist_ok=True)
    _write_new(images / _PAGE_NAME, page_payload)
    _write_new(images / _FRAGMENT_NAME, fragment_payload)
    _write_json(
        images / "image_manifest.json",
        {"images": [_manifest_entry(image) for image in image_rows]},
    )
    _write_json(images / _OUTLINE_NAME, _outline_payload(outline))
    _write_json(benchmarks / "labels.json", list(labels))
    provenance = envelope.content_mapping()
    provenance["id"] = envelope.id
    _write_json(benchmarks / "provenance.json", provenance)
    return LineGeometryFixture(
        envelope=envelope,
        images=image_rows,
        outline=outline,
        label_ids=tuple(uuid.UUID(str(row["id"])) for row in labels),
    )


def load_fragment_outline(path: Path) -> FragmentOutlineFile:
    """Read ``fragment_outline.json``. This function does not open labels."""
    if not isinstance(path, Path):
        raise TypeError("The fragment outline is a path.")
    try:
        loaded = json.loads(path.read_bytes())
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("The fragment outline is JSON.") from exc
    if not isinstance(loaded, dict):
        raise ValueError("The fragment outline is a JSON object.")
    fragment_id = _uuid_field(loaded.get("fragment_id"), "fragment_id")
    outline_id = _uuid_field(loaded.get("outline_revision_id"), "outline_revision_id")
    polygon = _polygon(loaded.get("polygon"))
    pixels = loaded.get("pixels_per_mm")
    uncertainty = loaded.get("uncertainty")
    image_name = loaded.get("image_name")
    if isinstance(pixels, bool) or not isinstance(pixels, int | float):
        raise ValueError("pixels_per_mm is a positive finite number.")
    if isinstance(uncertainty, bool) or not isinstance(uncertainty, int | float):
        raise ValueError("uncertainty is a finite number.")
    if pixels <= 0:
        raise ValueError("pixels_per_mm is a positive finite number.")
    if not isinstance(image_name, str) or image_name != Path(image_name).name:
        raise ValueError("The fragment outline names its TIFF.")
    if loaded.get("frame") != "source_pixels":
        raise ValueError("The detection outline is in source_pixels.")
    return FragmentOutlineFile(
        fragment_id=fragment_id,
        outline_revision_id=outline_id,
        polygon=polygon,
        pixels_per_mm=float(pixels),
        uncertainty=float(uncertainty),
        image_name=image_name,
    )


def _fragment_polygon() -> tuple[Point, ...]:
    return (
        (_FRAGMENT_X0, _FRAGMENT_Y0),
        (_FRAGMENT_X1, _FRAGMENT_Y0),
        (_FRAGMENT_X1, _FRAGMENT_Y1),
        (_FRAGMENT_X0, _FRAGMENT_Y1),
    )


def _label_row(
    *,
    fragment_id: uuid.UUID,
    outline_revision_id: uuid.UUID,
    centroid: Point,
    y_mm: float,
) -> dict[str, Any]:
    baseline = _subtract(((_LINE_X0, y_mm), (_LINE_X1, y_mm)), centroid)
    region = _subtract(_stroke_region(y_mm), centroid)
    body: dict[str, Any] = {
        "baseline": baseline,
        "fragment_id": str(fragment_id),
        "frame": "fragment_local_mm",
        "kind": "line_geometry",
        "outline_revision_id": str(outline_revision_id),
        "region": region,
    }
    row = dict(body)
    row["id"] = str(content_id(body))
    return row


def _stroke_region(y_mm: float) -> tuple[Point, ...]:
    top = y_mm - _STROKE_HALF_MM
    bottom = y_mm + _STROKE_HALF_MM
    return (
        (_LINE_X0, top),
        (_LINE_X1, top),
        (_LINE_X1, bottom),
        (_LINE_X0, bottom),
    )


def _subtract(points: Sequence[Point], origin: Point) -> tuple[Point, ...]:
    origin_x, origin_y = origin
    return tuple(
        (x_coord - origin_x, y_coord - origin_y) for x_coord, y_coord in points
    )


def _page_pixels(millimetres: float) -> int:
    pixels = millimetres * PIXELS_PER_MM
    if pixels != int(pixels) or int(pixels) < 1:
        raise ValueError("The page size is a whole number of pixels.")
    return int(pixels)


def _page_samples(width: int, height: int) -> bytes:
    samples = bytearray([255]) * (width * height)
    for y_mm in _LINE_Y:
        _paint_stroke(samples, width, height, y_mm)
    return bytes(samples)


def _paint_stroke(samples: bytearray, width: int, height: int, y_mm: float) -> None:
    top = y_mm - _STROKE_HALF_MM
    bottom = y_mm + _STROKE_HALF_MM
    for row in range(height):
        center_y = (row + 0.5) / PIXELS_PER_MM
        if center_y < top or center_y > bottom:
            continue
        for column in range(width):
            center_x = (column + 0.5) / PIXELS_PER_MM
            if _LINE_X0 <= center_x <= _LINE_X1:
                samples[row * width + column] = 0


def _crop_bounds(width: int, height: int) -> tuple[int, int, int, int]:
    columns = [
        column
        for column in range(width)
        if _inside((column + 0.5) / PIXELS_PER_MM, _FRAGMENT_X0, _FRAGMENT_X1)
    ]
    rows = [
        row
        for row in range(height)
        if _inside((row + 0.5) / PIXELS_PER_MM, _FRAGMENT_Y0, _FRAGMENT_Y1)
    ]
    if not columns or not rows:
        raise ValueError("The fragment covers at least one pixel.")
    return (columns[0], rows[0], columns[-1] + 1, rows[-1] + 1)


def _inside(value: float, lower: float, upper: float) -> bool:
    return lower <= value <= upper


def _crop_samples(
    page: bytes, page_width: int, crop: tuple[int, int, int, int]
) -> tuple[bytes, int, int]:
    x0, y0, x1, y1 = crop
    width = x1 - x0
    height = y1 - y0
    rows = bytearray()
    for row in range(y0, y1):
        start = row * page_width + x0
        rows.extend(page[start : start + width])
    return bytes(rows), width, height


def _crop_outline(crop: tuple[int, int, int, int]) -> tuple[Point, ...]:
    origin_x, origin_y, _x1, _y1 = crop
    return tuple(
        (
            x_mm * PIXELS_PER_MM - 0.5 - origin_x,
            y_mm * PIXELS_PER_MM - 0.5 - origin_y,
        )
        for x_mm, y_mm in _fragment_polygon()
    )


def _outline_payload(outline: FragmentOutlineFile) -> dict[str, Any]:
    return {
        "fragment_id": str(outline.fragment_id),
        "frame": "source_pixels",
        "image_name": outline.image_name,
        "outline_revision_id": str(outline.outline_revision_id),
        "pixels_per_mm": outline.pixels_per_mm,
        "polygon": outline.polygon,
        "uncertainty": outline.uncertainty,
    }


def _image_record(
    role: str, name: str, payload: bytes, width: int, height: int
) -> LineGeometryImage:
    return LineGeometryImage(
        role=role,
        name=name,
        content_hash=hash_value(payload),
        byte_length=len(payload),
        width=width,
        height=height,
    )


def _manifest_entry(image: LineGeometryImage) -> dict[str, Any]:
    return {
        "role": image.role,
        "name": image.name,
        "content_hash": image.content_hash,
        "byte_length": image.byte_length,
        "width": image.width,
        "height": image.height,
    }


def _require_code_version(code_version: str) -> None:
    if not isinstance(code_version, str) or code_version == "":
        raise ValueError("code_version is required.")


def _destination(path: Path) -> Path:
    checked = require_fixture_destination(path)
    if any(part in _FORBIDDEN_PARTS for part in checked.parts):
        raise ValueError(
            "The line-geometry fixture does not read or write "
            "data/, scans/, or real_data/."
        )
    return checked


def _require_absent(benchmarks: Path, images: Path) -> None:
    if (benchmarks / "labels.json").exists() or (
        benchmarks / "provenance.json"
    ).exists():
        raise ValueError("A line-geometry fixture is written once.")
    for name in (_PAGE_NAME, _FRAGMENT_NAME, "image_manifest.json", _OUTLINE_NAME):
        if (images / name).exists():
            raise ValueError("A line-geometry fixture is written once.")


def _write_new(path: Path, payload: bytes) -> None:
    try:
        write_new_file(path, payload)
    except ValueError as exc:
        raise ValueError("A line-geometry fixture is written once.") from exc


def _write_json(path: Path, value: object) -> None:
    _write_new(path, canonical_json_bytes(value))


def _uuid_field(value: object, label: str) -> uuid.UUID:
    if not isinstance(value, str):
        raise ValueError(f"{label} is a UUID.")
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ValueError(f"{label} is a UUID.") from exc


def _polygon(value: object) -> tuple[Point, ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise ValueError("The fragment outline is a polygon.")
    points: list[Point] = []
    for item in value:
        if (
            isinstance(item, str | bytes)
            or not isinstance(item, Sequence)
            or len(item) != 2
        ):
            raise ValueError("An outline vertex is an x and a y.")
        x_coord, y_coord = item
        if isinstance(x_coord, bool) or not isinstance(x_coord, int | float):
            raise ValueError("An outline vertex is an x and a y.")
        if isinstance(y_coord, bool) or not isinstance(y_coord, int | float):
            raise ValueError("An outline vertex is an x and a y.")
        points.append((float(x_coord), float(y_coord)))
    if len(points) < 3:
        raise ValueError("The fragment outline has at least three vertices.")
    return tuple(points)
