"""Crop supplied lines from a source image and recognize each crop.

The crop is a ``LineDerivative``: source hash, line id, crop parameter
blob and its hash, and the output hash. It is a derivative, not a source.
The source bytes are not modified.

Each reading is ``greek_line_htr`` version 1 run on that derivative. The
prediction path is the caller's predictor, which production sets to
``predict_line_text``. This module does not download weights, does not import the weight
fetch module, and does not detect lines. The caller supplies
each line in ``source_pixels``. The stored line is ``interpretation`` with
producer ``human``. The stored reading is ``interpretation`` with producer
``machine`` and text status ``ocr_inferred``. Acceptance does not re-type
that reading. No ``htr`` score is stored. ``random_seed`` is omitted.

A measured ``pixels_per_mm`` places the line in ``fragment_local_mm``. A
claimed resolution is not a calibration and is not an argument here.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from prw.fixture_tiff import DECODER_NAME as DERIVATIVE_DECODER_NAME
from prw.fixture_tiff import DECODER_VERSION as DERIVATIVE_DECODER_VERSION
from prw.fixture_tiff import FixtureSamples, read_fixture_tiff, write_fixture_tiff
from prw.frames import CoordinateFrame
from prw.identity import (
    ABSENT,
    canonical_json_bytes,
    content_id,
    hash_value,
    write_new_file,
)
from prw.ingest import IntegrityFailure, UnsupportedMediaType
from prw.lossless_tiff import DecodedRaster, TiffDecodeFailure, read_lossless_tiff
from prw.model_cache import LABEL_NOT_PINNED, LABEL_PINNED, PINNED_SHA256
from prw.pillow_raster import RasterDecodeFailure
from prw.provenance import (
    AlgorithmRun,
    ProvenanceEnvelope,
    StatusEvent,
    StatusStream,
    run_id_inputs,
)
from prw.readings import GraphemeHypothesis, ReadingHypothesis, ReadingLog
from prw.recognize import (
    ALGORITHM_NAME,
    ALGORITHM_VERSION,
    grapheme_texts,
    model_hash_for_weights,
    recognition_parameters,
    storage_text,
)
from prw.scale import PIXEL_CENTER, CallerScale, ScaledOutline, ScaleLog
from prw.segment import (
    FailedSegmentation,
    SegmentationLog,
    SegmentedOutline,
)
from prw.text_lines import Point, TextLineHypothesis, TextLineOrder

type Predictor = Callable[[bytes, Path], str]
type Raster = FixtureSamples | DecodedRaster
type Stop = (
    IntegrityFailure
    | UnsupportedMediaType
    | TiffDecodeFailure
    | RasterDecodeFailure
    | FailedSegmentation
)

SEGMENTER_VERSION = "none"


@dataclass(frozen=True, slots=True)
class SuppliedLine:
    """One caller-supplied line in ``source_pixels``. Not a detected line."""

    baseline: tuple[Point, ...]
    region: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class LineHtrRequest:
    """Inputs for one fragment. Image bytes stay with the caller."""

    presented: bytes
    label: str
    lines: tuple[SuppliedLine, ...]
    foreground_threshold: int
    pixels_per_mm: float
    uncertainty: float
    operator_id: str
    session_id: str
    weight_bytes: bytes
    model_path: Path
    code_version: str
    runtime_version: str
    recorded_at: str
    derivative_dir: Path
    script: str = "Grek"
    language: str = "grc"
    expected_hash: str | None = None
    project_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class LineDerivative:
    """One cropped line image. It cites the source. It is not a source.

    ``model_hash`` is ``absent`` because the crop uses no weights.
    ``random_seed`` is omitted. The path is where the bytes were written
    and is not part of the content id.
    """

    source_hash: str
    line_id: uuid.UUID
    parameter_blob: str
    parameter_hash: str
    output_hash: str
    code_version: str
    decoder_name: str
    decoder_version: str
    model_hash: str
    path: Path

    def content_mapping(self) -> dict[str, Any]:
        """Crop identity. The path is where the bytes were written."""
        return {
            "code_version": self.code_version,
            "decoder_name": self.decoder_name,
            "decoder_version": self.decoder_version,
            "line_id": self.line_id,
            "model_hash": self.model_hash,
            "output_hash": self.output_hash,
            "parameter_blob": self.parameter_blob,
            "parameter_hash": self.parameter_hash,
            "source_hash": self.source_hash,
        }

    def __post_init__(self) -> None:
        if self.model_hash != ABSENT:
            raise ValueError("A line crop uses no model. model_hash is absent.")
        if self.parameter_hash != hash_value(self.parameter_blob.encode("utf-8")):
            raise ValueError("parameter_hash does not match parameter_blob.")


@dataclass(frozen=True, slots=True)
class LineHtrReading:
    """One machine reading of one derivative."""

    line: TextLineHypothesis
    derivative: LineDerivative
    run: AlgorithmRun
    reading: ReadingHypothesis
    graphemes: tuple[GraphemeHypothesis, ...]
    proposed: tuple[StatusEvent, ...]

    def __post_init__(self) -> None:
        if self.reading.epistemic_class != "interpretation":
            raise ValueError("A line reading's epistemic class is interpretation.")
        if self.reading.producer != "machine":
            raise ValueError("A line reading has producer machine.")
        if self.reading.text_line_id != self.line.id:
            raise ValueError("A line reading cites its text line.")
        if self.line.epistemic_class != "interpretation":
            raise ValueError("A supplied line's epistemic class is interpretation.")
        if self.line.producer != "human":
            raise ValueError("A supplied line has producer human.")
        if any(item.text_status != "ocr_inferred" for item in self.graphemes):
            raise ValueError("Stored graphemes are ocr_inferred.")
        if self.run.reading_ids != (self.reading.id,):
            raise ValueError("The run records the reading it produced.")
        if self.run.line_ids or self.run.line_order_ids:
            raise ValueError("Recognizing a supplied line does not produce a line.")
        if self.run.provenance.algorithm_name != ALGORITHM_NAME:
            raise ValueError("The reading algorithm is greek_line_htr.")
        if self.run.provenance.algorithm_version != ALGORITHM_VERSION:
            raise ValueError("The reading algorithm version is 1.")
        if self.run.provenance.random_seed is not None:
            raise ValueError("greek_line_htr version 1 omits random_seed.")


@dataclass(frozen=True, slots=True)
class LineHtrBatch:
    """Supplied lines, their order, and one machine reading per line."""

    fragment_id: uuid.UUID
    frame: CoordinateFrame
    lines: tuple[TextLineHypothesis, ...]
    order: TextLineOrder
    readings: tuple[LineHtrReading, ...]
    line_events: tuple[StatusEvent, ...]
    model_label: str

    def records(self) -> tuple[object, ...]:
        """Codec records. Derivative files are not records."""
        found: list[object] = [self.frame, self.order, *self.lines, *self.line_events]
        for item in self.readings:
            found.extend(
                (
                    item.run.provenance,
                    item.run,
                    item.reading,
                    *item.graphemes,
                    *item.proposed,
                )
            )
        return tuple(found)


@dataclass(frozen=True, slots=True)
class LineHtrStopped:
    """Ingest, decode, or segmentation stopped before a reading."""

    stop: Stop


@dataclass(frozen=True, slots=True)
class LineHtrFailed:
    """The predictor failed. No reading is stored for that line.

    Readings completed before the failure stay.
    """

    run: AlgorithmRun
    detail: str
    lines: tuple[TextLineHypothesis, ...]
    readings: tuple[LineHtrReading, ...] = ()

    def __post_init__(self) -> None:
        if self.run.status != "failed" or self.run.attempt_id is None:
            raise ValueError("A failed line recognition stores a failed run.")
        if self.run.reading_ids:
            raise ValueError("A failed line recognition stores no reading.")
        if self.detail == "":
            raise ValueError("A failed line recognition names the runtime error.")


@dataclass(frozen=True, slots=True)
class LineHtrCancelled:
    """Cancel before a prediction. Completed readings, if any, stay."""

    stage: Literal["crop", "recognize"]
    readings: tuple[LineHtrReading, ...] = ()
    lines: tuple[TextLineHypothesis, ...] = ()


def parse_line_geometry(payload: object) -> tuple[SuppliedLine, ...]:
    """Read caller-supplied lines. A detector payload is refused."""
    if not isinstance(payload, Mapping):
        raise ValueError("Line geometry is a JSON object.")
    unknown = sorted(set(payload) - {"lines"})
    if unknown:
        raise ValueError("Line geometry lists supplied lines and nothing else.")
    raw_lines = payload.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise ValueError("Line geometry lists at least one line.")
    parsed: list[SuppliedLine] = []
    for item in raw_lines:
        if not isinstance(item, Mapping):
            raise ValueError("A supplied line has a baseline and a region.")
        extra = sorted(set(item) - {"baseline", "region"})
        if extra:
            raise ValueError("A supplied line has a baseline and a region.")
        parsed.append(
            SuppliedLine(
                baseline=_vertices(item.get("baseline"), minimum=2, label="baseline"),
                region=_vertices(item.get("region"), minimum=3, label="region"),
            )
        )
    return tuple(parsed)


def recognize_lines(
    request: LineHtrRequest,
    predict: Predictor,
    *,
    should_cancel: Callable[[], bool] | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> LineHtrBatch | LineHtrStopped | LineHtrFailed | LineHtrCancelled:
    """Crop each supplied line and run ``greek_line_htr`` version 1 on it.

    ``predict`` receives the derivative bytes and the local model path.
    This function does not open a network connection.
    """
    if not isinstance(request.presented, bytes | bytearray):
        raise TypeError("recognize_lines reads caller-supplied image bytes.")
    if not request.lines:
        raise ValueError("recognize_lines needs at least one supplied line.")
    if not isinstance(request.derivative_dir, Path):
        raise TypeError("derivative_dir is a directory path.")
    if on_stage is not None:
        on_stage("crop")
    if _cancelled(should_cancel):
        return LineHtrCancelled(stage="crop")
    presented = bytes(request.presented)
    project_id = request.project_id
    if project_id is None:
        project_id = content_id(["recognize-lines", request.label])
    elif not isinstance(project_id, uuid.UUID):
        raise TypeError("project_id is a UUID.")
    segmented = SegmentationLog().segment(
        presented,
        project_id=project_id,
        label=request.label,
        foreground_threshold=request.foreground_threshold,
        code_version=request.code_version,
        recorded_at=request.recorded_at,
        expected_hash=request.expected_hash,
    )
    if not isinstance(segmented, SegmentedOutline):
        return LineHtrStopped(stop=segmented)
    scale = CallerScale(
        pixels_per_mm=request.pixels_per_mm,
        uncertainty=request.uncertainty,
        producer="human",
    )
    scaled = ScaleLog().apply(
        segmented.outline,
        segmented.frame,
        scale,
        source_hashes=(segmented.run.provenance.source_hashes[0],),
        code_version=request.code_version,
        decoder_name=segmented.run.provenance.decoder_name,
        decoder_version=segmented.run.provenance.decoder_version,
        recorded_at=request.recorded_at,
    )
    if not isinstance(scaled, ScaledOutline):
        raise ValueError("A measured scale places the fragment in fragment_local_mm.")
    raster = _raster(presented)
    if not isinstance(raster, FixtureSamples | DecodedRaster):
        return LineHtrStopped(stop=raster)
    lines = tuple(
        _stored_line(item, scaled, request.operator_id, request.session_id)
        for item in request.lines
    )
    order = TextLineOrder.create_human(
        fragment_id=scaled.outline.fragment_id,
        order_alternatives=(tuple(line.id for line in lines),),
        operator_id=request.operator_id,
        session_id=request.session_id,
    )
    status = StatusStream()
    line_events = [
        status.append(
            target_id=line.id,
            status="proposed",
            recorded_at=request.recorded_at,
            actor=request.operator_id,
        )
        for line in lines
    ]
    line_events.append(
        status.append(
            target_id=order.id,
            status="proposed",
            recorded_at=request.recorded_at,
            actor=request.operator_id,
        )
    )
    crops = tuple(
        _crop_bytes(
            raster,
            supplied.region,
            source_hash=segmented.run.provenance.source_hashes[0],
            line=line,
            request=request,
            source_decoder_name=raster.decoder_name,
            source_decoder_version=raster.decoder_version,
        )
        for supplied, line in zip(request.lines, lines, strict=True)
    )
    if _cancelled(should_cancel):
        return LineHtrCancelled(stage="recognize", lines=lines)
    if on_stage is not None:
        on_stage("recognize")
    readings: list[LineHtrReading] = []
    log = ReadingLog()
    for line, crop in zip(lines, crops, strict=True):
        if _cancelled(should_cancel):
            return LineHtrCancelled(
                stage="recognize", lines=lines, readings=tuple(readings)
            )
        derivative = _write_derivative(crop, request.derivative_dir)
        try:
            prediction = predict(crop.payload, request.model_path)
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            failed = _fail(crop, request, detail=detail)
            return LineHtrFailed(
                run=failed,
                detail=detail,
                lines=lines,
                readings=tuple(readings),
            )
        if not isinstance(prediction, str):
            raise TypeError("The predictor returns text.")
        readings.append(
            _store_reading(
                log,
                status,
                line=line,
                derivative=derivative,
                prediction=prediction,
                request=request,
            )
        )
    weight_hash = model_hash_for_weights(request.weight_bytes)
    pinned = weight_hash == "sha256:" + PINNED_SHA256
    return LineHtrBatch(
        fragment_id=scaled.outline.fragment_id,
        frame=scaled.frame,
        lines=lines,
        order=order,
        readings=tuple(readings),
        line_events=tuple(line_events),
        model_label=LABEL_PINNED if pinned else LABEL_NOT_PINNED,
    )


@dataclass(frozen=True, slots=True)
class _Crop:
    payload: bytes
    derivative: LineDerivative


def _stored_line(
    supplied: SuppliedLine,
    scaled: ScaledOutline,
    operator_id: str,
    session_id: str,
) -> TextLineHypothesis:
    return TextLineHypothesis.create_human(
        fragment_id=scaled.outline.fragment_id,
        outline_revision_id=scaled.outline.id,
        frame_id=scaled.frame.id,
        baseline=_to_millimetres(supplied.baseline, scaled),
        region=_to_millimetres(supplied.region, scaled),
        operator_id=operator_id,
        session_id=session_id,
    )


def _to_millimetres(
    points: tuple[Point, ...], scaled: ScaledOutline
) -> tuple[Point, ...]:
    transform = scaled.transform
    offset_x, offset_y = PIXEL_CENTER
    scale = transform.uniform_scale
    return tuple(
        (
            (x_coord + offset_x) / scale + transform.translation_x,
            (y_coord + offset_y) / scale + transform.translation_y,
        )
        for x_coord, y_coord in points
    )


def _crop_bytes(
    raster: Raster,
    region: tuple[Point, ...],
    *,
    source_hash: str,
    line: TextLineHypothesis,
    request: LineHtrRequest,
    source_decoder_name: str,
    source_decoder_version: str,
) -> _Crop:
    x0, y0, x1, y1 = _pixel_window(region, raster.width, raster.height)
    width = x1 - x0
    rows = bytearray()
    for y_coord in range(y0, y1):
        start = y_coord * raster.width + x0
        rows.extend(raster.samples[start : start + width])
    payload = write_fixture_tiff(width, y1 - y0, bytes(rows))
    parameters = {
        "pixel_center": [PIXEL_CENTER[0], PIXEL_CENTER[1]],
        "pixel_window": {"x0": x0, "x1": x1, "y0": y0, "y1": y1},
        "pixels_per_mm": request.pixels_per_mm,
        "region_source_pixels": region,
        "runtime": "kraken",
        "runtime_version": request.runtime_version,
        "segmenter": "none",
        "segmenter_version": SEGMENTER_VERSION,
        "source_decoder_name": source_decoder_name,
        "source_decoder_version": source_decoder_version,
        "uncertainty": request.uncertainty,
        "window": "half_open_integer_corners",
    }
    blob = canonical_json_bytes(parameters).decode("utf-8")
    output_hash = hash_value(payload)
    derivative = LineDerivative(
        source_hash=source_hash,
        line_id=line.id,
        parameter_blob=blob,
        parameter_hash=hash_value(blob.encode("utf-8")),
        output_hash=output_hash,
        code_version=request.code_version,
        decoder_name=DERIVATIVE_DECODER_NAME,
        decoder_version=DERIVATIVE_DECODER_VERSION,
        model_hash=ABSENT,
        path=request.derivative_dir / f"{line.id}.tif",
    )
    return _Crop(payload=payload, derivative=derivative)


def _write_derivative(crop: _Crop, directory: Path) -> LineDerivative:
    directory.mkdir(parents=True, exist_ok=True)
    write_new_file(crop.derivative.path, crop.payload)
    return crop.derivative


def _store_reading(
    log: ReadingLog,
    status: StatusStream,
    *,
    line: TextLineHypothesis,
    derivative: LineDerivative,
    prediction: str,
    request: LineHtrRequest,
) -> LineHtrReading:
    parameters = recognition_parameters(
        request.script, request.language, request.runtime_version
    )
    parameters["segmenter_version"] = SEGMENTER_VERSION
    envelope = ProvenanceEnvelope.create(
        source_hashes=(derivative.output_hash,),
        parameters=parameters,
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=request.code_version,
        decoder_name=derivative.decoder_name,
        decoder_version=derivative.decoder_version,
        model_hash=model_hash_for_weights(request.weight_bytes),
    )
    texts = grapheme_texts(storage_text(prediction))
    run_id = content_id(run_id_inputs(envelope, "completed", None))
    draft = ReadingHypothesis.create(
        run_id=run_id,
        anchor_id=line.fragment_id,
        texts=texts,
        grapheme_ids=tuple(uuid.UUID(int=index + 1) for index in range(len(texts))),
        script=request.script,
        language=request.language,
        provenance_id=envelope.id,
        text_line_id=line.id,
    )
    graphemes = tuple(
        GraphemeHypothesis.create(
            reading_id=draft.id,
            text=text,
            frame_id=line.frame_id,
            ink_region=line.region,
            run_id=run_id,
            position=index,
        )
        for index, text in enumerate(texts)
    )
    reading = replace(draft, grapheme_ids=tuple(item.id for item in graphemes))
    run = AlgorithmRun.create(
        envelope,
        status="completed",
        started_at=request.recorded_at,
        reading_ids=(reading.id,),
    )
    if run.id != run_id:
        raise ValueError("The completed run id does not match its inputs.")
    proposed = log.insert(
        status,
        reading,
        graphemes,
        recorded_at=request.recorded_at,
        actor=str(run.id),
    )
    return LineHtrReading(
        line=line,
        derivative=derivative,
        run=run,
        reading=reading,
        graphemes=graphemes,
        proposed=proposed,
    )


def _fail(crop: _Crop, request: LineHtrRequest, *, detail: str) -> AlgorithmRun:
    parameters = recognition_parameters(
        request.script, request.language, request.runtime_version
    )
    parameters["segmenter_version"] = SEGMENTER_VERSION
    envelope = ProvenanceEnvelope.create(
        source_hashes=(crop.derivative.output_hash,),
        parameters=parameters,
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=request.code_version,
        decoder_name=crop.derivative.decoder_name,
        decoder_version=crop.derivative.decoder_version,
        model_hash=model_hash_for_weights(request.weight_bytes),
    )
    return AlgorithmRun.create(
        envelope,
        status="failed",
        started_at=request.recorded_at,
    )


def _pixel_window(
    region: tuple[Point, ...], width: int, height: int
) -> tuple[int, int, int, int]:
    """Half-open pixel window of integer corners. ``x1`` and ``y1`` are exclusive."""
    x0 = math.floor(min(point[0] for point in region))
    y0 = math.floor(min(point[1] for point in region))
    x1 = math.ceil(max(point[0] for point in region))
    y1 = math.ceil(max(point[1] for point in region))
    if x1 <= x0 or y1 <= y0:
        raise ValueError("The line region covers no pixels.")
    if x0 < 0 or y0 < 0 or x1 > width or y1 > height:
        raise ValueError("The line region is outside the source image.")
    return x0, y0, x1, y1


def _raster(presented: bytes) -> Raster | TiffDecodeFailure:
    fixture = read_fixture_tiff(presented)
    if isinstance(fixture, FixtureSamples):
        return fixture
    return read_lossless_tiff(presented)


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


def _cancelled(should_cancel: Callable[[], bool] | None) -> bool:
    return should_cancel is not None and should_cancel()
