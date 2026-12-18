"""Detect text lines on one fragment image.

The inputs are a verified fragment TIFF and the fragment outline in
``source_pixels``. The outputs are ``TextLineHypothesis`` rows, epistemic
class ``interpretation``, producer ``machine``, with the baseline and the
region in ``fragment_local_mm``, plus one ``TextLineOrder`` when at least
one line is found. A line row has no order index. No line yields no
``TextLineOrder`` and no HTR call. This module does not call
``greek_line_htr`` and does not write a reading. Physical hypotheses are
not read or written.

The segmenter is ``blla.mlmodel`` inside the installed Kraken 7.1.1 wheel.
The file is hashed from that wheel. Nothing is downloaded. Kraken stamps
``uuid4`` ids on its containers. Those ids are discarded. The stored
geometry comes from ``model.eval`` and ``torch.no_grad`` on CPU with
autocast off, and this module draws no seed, so the envelope omits
``random_seed``.

The optional ``htr`` group supplies Kraken. This module does not import
it until a detection call uses the bundled segmenter. It does not import
the line-geometry generator, the comparison writer, or ``prw.model_fetch``,
and it does not open the BenchmarkLabel store. Detection does not run on
a Qt UI thread: the caller is the headless command.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import math
import uuid
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import resources
from typing import Any

from prw.fixture_tiff import FixtureSamples, read_fixture_tiff
from prw.frames import CoordinateFrame, polygon_centroid
from prw.identity import content_id, hash_value, require_hash
from prw.lossless_tiff import DecodedRaster, read_lossless_tiff
from prw.provenance import (
    AlgorithmRun,
    ProvenanceEnvelope,
    StatusEvent,
    StatusStream,
    run_id_inputs,
)
from prw.scale import PIXEL_CENTER, CallerScale
from prw.text_lines import Point, TextLineHypothesis, TextLineOrder

ALGORITHM_NAME = "bundled_kraken_segmenter"
ALGORITHM_VERSION = "1"
SEGMENTER_FILENAME = "blla.mlmodel"
SEGMENTER_LICENSE = "Apache-2.0"
SEGMENTER_LICENSE_SOURCE = (
    "Kraken 7.1.1 wheel License-Expression is Apache-2.0. "
    "blla.mlmodel kraken_meta has no license field."
)
_LOCKED_RUNTIME = "7.1.1"
_DEVICE = "cpu"
_TEXT_DIRECTION = "horizontal-lr"
_INSTALL_MESSAGE = (
    "Line detection needs the htr dependency group, which is not installed. "
    "Install it with: uv sync --group htr. "
    "The segmenter is the file bundled in that wheel. It is not downloaded."
)

type Segmenter = Callable[["DecodedFragment"], "PixelPageLines"]


class LineDetectionUnavailable(ValueError):
    """Kraken 7.1.1 is not installed. No segmenter file is fetched."""


@dataclass(frozen=True, slots=True)
class DecodedFragment:
    """Grayscale samples of the fragment TIFF. Not a new source."""

    samples: bytes
    width: int
    height: int
    decoder_name: str
    decoder_version: str


@dataclass(frozen=True, slots=True)
class PixelLine:
    """One segmenter line in ``source_pixels``."""

    baseline: tuple[Point, ...]
    region: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class PixelPageLines:
    """Lines in the segmenter's returned order."""

    lines: tuple[PixelLine, ...]


@dataclass(frozen=True, slots=True)
class BundledSegmenter:
    """The segmenter file inside the locked wheel."""

    filename: str
    license: str
    license_source: str
    model_hash: str
    runtime_version: str


@dataclass(frozen=True, slots=True)
class LineDetection:
    """Machine lines on one fragment. HTR is not called."""

    envelope: ProvenanceEnvelope
    run: AlgorithmRun
    frame: CoordinateFrame
    lines: tuple[TextLineHypothesis, ...]
    order: TextLineOrder | None
    events: tuple[StatusEvent, ...]
    htr_called: bool

    def __post_init__(self) -> None:
        if self.htr_called:
            raise ValueError("Line detection does not call HTR.")
        if self.frame.kind != "fragment_local_mm":
            raise ValueError("A detected line is in fragment_local_mm.")
        if self.run.join_ids or self.run.assembly_ids or self.run.reading_ids:
            raise ValueError(
                "Line detection leaves physical hypotheses and readings in place."
            )
        if self.envelope.random_seed is not None:
            raise ValueError("bundled_kraken_segmenter version 1 omits random_seed.")
        if self.lines:
            order = self.order
            if order is None:
                raise ValueError("Detected lines have one TextLineOrder.")
            if self.run.line_ids != tuple(line.id for line in self.lines):
                raise ValueError("The run records the lines it produced.")
            if self.run.line_order_ids != (order.id,):
                raise ValueError("The run records the text-line order it produced.")
        elif self.order is not None or self.run.line_ids or self.run.line_order_ids:
            raise ValueError("No line yields no text-line order and no HTR call.")
        for line in self.lines:
            if line.epistemic_class != "interpretation" or line.producer != "machine":
                raise ValueError(
                    "A detected line is interpretation with producer machine."
                )
            if line.frame_id != self.frame.id:
                raise ValueError("A detected line cites the fragment_local_mm frame.")


@dataclass(frozen=True, slots=True)
class LineDetectionFailed:
    """The segmenter raised. No line and no reading are stored."""

    run: AlgorithmRun
    detail: str

    def __post_init__(self) -> None:
        if self.run.status != "failed" or self.run.attempt_id is None:
            raise ValueError("A failed line detection stores a failed run.")
        if self.run.line_ids or self.run.reading_ids:
            raise ValueError("A failed line detection stores no line and no reading.")
        if self.detail == "":
            raise ValueError("A failed line detection names the runtime error.")


def bundled_segmenter() -> BundledSegmenter:
    """Hash ``blla.mlmodel`` from the installed Kraken 7.1.1 wheel.

    The digest is the file, not the wheel. The function does not download
    the file and does not fetch Zenodo record 22879549.
    """
    version = _require_runtime()
    path = resources.files("kraken").joinpath(SEGMENTER_FILENAME)
    if not path.is_file():
        raise ValueError(
            "Kraken 7.1.1 does not contain blla.mlmodel. "
            "Line detection does not download a segmenter."
        )
    digest = hash_value(path.read_bytes())
    return BundledSegmenter(
        filename=SEGMENTER_FILENAME,
        license=SEGMENTER_LICENSE,
        license_source=SEGMENTER_LICENSE_SOURCE,
        model_hash=digest,
        runtime_version=version,
    )


def detect_text_lines(
    presented: bytes | bytearray,
    *,
    outline_source_pixels: Sequence[object],
    fragment_id: uuid.UUID,
    outline_revision_id: uuid.UUID,
    pixels_per_mm: float,
    uncertainty: float,
    code_version: str,
    recorded_at: str,
    expected_hash: str | None = None,
    segmenter: Segmenter | None = None,
    model_hash: str | None = None,
) -> LineDetection | LineDetectionFailed:
    """Detect lines on ``presented`` and place them in ``fragment_local_mm``.

    ``segmenter`` is omitted in production. The bundled segmenter then
    runs, and ``model_hash`` is the SHA-256 of ``blla.mlmodel``. A caller
    that passes ``segmenter`` also passes ``model_hash`` and this function
    does not import Kraken.
    """
    if not isinstance(presented, bytes | bytearray):
        raise TypeError("Line detection reads fragment TIFF bytes.")
    payload = bytes(presented)
    source_hash = hash_value(payload)
    if expected_hash is not None and require_hash(expected_hash) != source_hash:
        raise ValueError("The fragment image hash does not match the stored hash.")
    raster = _decode(payload)
    scale = CallerScale(
        pixels_per_mm=pixels_per_mm,
        uncertainty=uncertainty,
        producer="human",
    )
    outline = _vertices(outline_source_pixels, minimum=3, label="outline")
    translation = _translation(outline, scale.pixels_per_mm)
    local_outline = _to_millimetres(outline, scale.pixels_per_mm, translation)
    frame = CoordinateFrame.fragment_local_mm(
        owner_id=_uuid(fragment_id, "fragment_id"),
        establishing_outline_revision_id=_uuid(
            outline_revision_id, "outline_revision_id"
        ),
        polygon=local_outline,
    )
    if segmenter is None:
        identity = bundled_segmenter()
        stored_hash = identity.model_hash
        runtime_version = identity.runtime_version
    else:
        if model_hash is None:
            raise ValueError("An injected segmenter still names a model_hash.")
        stored_hash = require_hash(model_hash)
        if stored_hash == "absent":
            raise ValueError("Line detection records the segmenter file hash.")
        runtime_version = _LOCKED_RUNTIME
        identity = BundledSegmenter(
            filename=SEGMENTER_FILENAME,
            license=SEGMENTER_LICENSE,
            license_source=SEGMENTER_LICENSE_SOURCE,
            model_hash=stored_hash,
            runtime_version=runtime_version,
        )
    envelope = ProvenanceEnvelope.create(
        source_hashes=(source_hash,),
        parameters=_parameters(scale, identity),
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=raster.decoder_name,
        decoder_version=raster.decoder_version,
        model_hash=stored_hash,
    )
    try:
        page = _kraken_segment(raster) if segmenter is None else segmenter(raster)
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        failed = AlgorithmRun.create(
            envelope,
            status="failed",
            started_at=recorded_at,
        )
        return LineDetectionFailed(run=failed, detail=detail)
    if not isinstance(page, PixelPageLines):
        raise TypeError("The segmenter returns pixel lines.")
    return _assemble(
        page,
        envelope=envelope,
        frame=frame,
        pixels_per_mm=scale.pixels_per_mm,
        translation=translation,
        recorded_at=recorded_at,
    )


def _parameters(scale: CallerScale, identity: BundledSegmenter) -> dict[str, Any]:
    return {
        "autocast": False,
        "device": _DEVICE,
        "pixel_center": [PIXEL_CENTER[0], PIXEL_CENTER[1]],
        "pixels_per_mm": scale.pixels_per_mm,
        "runtime": "kraken",
        "runtime_version": identity.runtime_version,
        "segmenter_container_ids": "discarded",
        "segmenter_filename": identity.filename,
        "segmenter_license": identity.license,
        "segmenter_license_source": identity.license_source,
        "text_direction": _TEXT_DIRECTION,
        "uncertainty": scale.uncertainty,
        "zero_area_boundary": "omitted",
    }


def _assemble(
    page: PixelPageLines,
    *,
    envelope: ProvenanceEnvelope,
    frame: CoordinateFrame,
    pixels_per_mm: float,
    translation: Point,
    recorded_at: str,
) -> LineDetection:
    page = PixelPageLines(
        lines=tuple(item for item in page.lines if _has_area(item.region))
    )
    if not page.lines:
        run = AlgorithmRun.create(
            envelope,
            status="completed",
            started_at=recorded_at,
        )
        return LineDetection(
            envelope=envelope,
            run=run,
            frame=frame,
            lines=(),
            order=None,
            events=(),
            htr_called=False,
        )
    outline_id = frame.establishing_outline_revision_id
    if outline_id is None:
        raise ValueError("fragment_local_mm cites the establishing outline.")
    run_id = content_id(run_id_inputs(envelope, "completed", None))
    lines = tuple(
        TextLineHypothesis.create(
            fragment_id=frame.owner_id,
            outline_revision_id=outline_id,
            frame_id=frame.id,
            baseline=_to_millimetres(item.baseline, pixels_per_mm, translation),
            region=_to_millimetres(item.region, pixels_per_mm, translation),
            run_id=run_id,
            provenance_id=envelope.id,
        )
        for item in page.lines
    )
    order = TextLineOrder.create(
        fragment_id=frame.owner_id,
        order_alternatives=(tuple(line.id for line in lines),),
        run_id=run_id,
        provenance_id=envelope.id,
    )
    run = AlgorithmRun.create(
        envelope,
        status="completed",
        started_at=recorded_at,
        line_ids=tuple(line.id for line in lines),
        line_order_ids=(order.id,),
    )
    if run.id != run_id:
        raise ValueError("The completed run id does not match its inputs.")
    status = StatusStream()
    events = [
        status.append(
            target_id=line.id,
            status="proposed",
            recorded_at=recorded_at,
            actor=str(run.id),
        )
        for line in lines
    ]
    events.append(
        status.append(
            target_id=order.id,
            status="proposed",
            recorded_at=recorded_at,
            actor=str(run.id),
        )
    )
    return LineDetection(
        envelope=envelope,
        run=run,
        frame=frame,
        lines=lines,
        order=order,
        events=tuple(events),
        htr_called=False,
    )


def _kraken_segment(image: DecodedFragment) -> PixelPageLines:
    _require_runtime()
    blla: Any = importlib.import_module("kraken.blla")
    pil_image: Any = importlib.import_module("PIL.Image")
    picture = pil_image.frombytes("L", (image.width, image.height), image.samples)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        segmented = blla.segment(
            picture,
            text_direction=_TEXT_DIRECTION,
            model=None,
            device=_DEVICE,
            autocast=False,
        )
    raw_lines = getattr(segmented, "lines", None)
    if raw_lines is None:
        raise ValueError("The segmenter returned no line list.")
    parsed: list[PixelLine] = []
    for item in raw_lines:
        baseline = getattr(item, "baseline", None)
        boundary = getattr(item, "boundary", None)
        if baseline is None or boundary is None:
            raise ValueError(
                "The segmenter returned a line without a baseline and a region."
            )
        parsed.append(
            PixelLine(
                baseline=_vertices(baseline, minimum=2, label="baseline"),
                region=_open_region(boundary),
            )
        )
    return PixelPageLines(lines=tuple(parsed))


def _require_runtime() -> str:
    try:
        version = importlib.metadata.version("kraken")
        importlib.import_module("kraken")
    except (ImportError, importlib.metadata.PackageNotFoundError) as exc:
        raise LineDetectionUnavailable(_INSTALL_MESSAGE) from exc
    if version != _LOCKED_RUNTIME:
        raise ValueError(
            "Line detection uses the segmenter bundled with Kraken 7.1.1. "
            f"The installed version is {version}."
        )
    return version


def _decode(payload: bytes) -> DecodedFragment:
    fixture = read_fixture_tiff(payload)
    if isinstance(fixture, FixtureSamples):
        return DecodedFragment(
            samples=fixture.samples,
            width=fixture.width,
            height=fixture.height,
            decoder_name=fixture.decoder_name,
            decoder_version=fixture.decoder_version,
        )
    decoded = read_lossless_tiff(payload)
    if not isinstance(decoded, DecodedRaster):
        raise ValueError("The fragment image is a lossless grayscale TIFF.")
    return DecodedFragment(
        samples=decoded.samples,
        width=decoded.width,
        height=decoded.height,
        decoder_name=decoded.decoder_name,
        decoder_version=decoded.decoder_version,
    )


def _translation(outline: tuple[Point, ...], pixels_per_mm: float) -> Point:
    offset_x, offset_y = PIXEL_CENTER
    centers = tuple(
        (x_coord + offset_x, y_coord + offset_y) for x_coord, y_coord in outline
    )
    centroid_x, centroid_y = polygon_centroid(centers)
    return (-centroid_x / pixels_per_mm, -centroid_y / pixels_per_mm)


def _to_millimetres(
    points: tuple[Point, ...],
    pixels_per_mm: float,
    translation: Point,
) -> tuple[Point, ...]:
    offset_x, offset_y = PIXEL_CENTER
    shift_x, shift_y = translation
    return tuple(
        (
            (x_coord + offset_x) / pixels_per_mm + shift_x,
            (y_coord + offset_y) / pixels_per_mm + shift_y,
        )
        for x_coord, y_coord in points
    )


def _has_area(points: tuple[Point, ...]) -> bool:
    cleaned: list[Point] = []
    for point in points:
        if not cleaned or point != cleaned[-1]:
            cleaned.append(point)
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1]:
        cleaned = cleaned[:-1]
    if len(cleaned) < 3:
        return False
    area = 0.0
    for start, end in zip(cleaned, cleaned[1:] + cleaned[:1], strict=True):
        area += start[0] * end[1] - end[0] * start[1]
    return area != 0.0


def _open_region(value: object) -> tuple[Point, ...]:
    points = _vertices(value, minimum=3, label="region")
    if len(points) >= 4 and points[0] == points[-1]:
        points = points[:-1]
    if len(points) < 3:
        raise ValueError("A region has at least 3 vertices.")
    return points


def _vertices(value: object, *, minimum: int, label: str) -> tuple[Point, ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise ValueError(f"A {label} is ordered vertices.")
    points: list[Point] = []
    for item in value:
        if (
            isinstance(item, str | bytes)
            or not isinstance(item, Sequence)
            or len(item) != 2
        ):
            raise ValueError(f"A {label} vertex is an x and a y.")
        x_coord, y_coord = item
        if isinstance(x_coord, bool) or not isinstance(x_coord, int | float):
            raise ValueError(f"A {label} vertex is an x and a y.")
        if isinstance(y_coord, bool) or not isinstance(y_coord, int | float):
            raise ValueError(f"A {label} vertex is an x and a y.")
        x_number = float(x_coord)
        y_number = float(y_coord)
        if not math.isfinite(x_number) or not math.isfinite(y_number):
            raise ValueError(f"A {label} vertex is a finite number.")
        points.append((x_number, y_number))
    if len(points) < minimum:
        raise ValueError(f"A {label} has at least {minimum} vertices.")
    return tuple(points)


def _uuid(value: object, label: str) -> uuid.UUID:
    if not isinstance(value, uuid.UUID):
        raise TypeError(f"{label} is a UUID.")
    return value
