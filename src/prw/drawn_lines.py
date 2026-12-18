"""Hand-drawn text lines in ``fragment_local_mm``.

A drawn line is an interpretation. The producer is ``human``. The baseline
and the region are in ``fragment_local_mm``. Source-pixel geometry is the
inverse of the measured scale, so ``recognize_lines`` can crop that line.
This module does not detect lines, does not read an image, and does not
import the weight fetch module.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prw.frames import CoordinateFrame
from prw.htr_lines import SuppliedLine
from prw.provenance import AlgorithmRun, ProvenanceEnvelope, StatusEvent
from prw.readings import GraphemeHypothesis, ReadingHypothesis
from prw.store import ProjectStore
from prw.text_lines import Point, TextLineHypothesis, TextLineOrder

LINE_CAPTION = "Hand-drawn line, interpretation, producer human, fragment_local_mm."
NO_MODEL = (
    "No model in cache. Download PP-OCRv6 medium, 63.8 MB, Apache-2.0, "
    "from zenodo.org. Only a file request is made; no project data leaves "
    "the machine."
)
DRAW_LINES = "Draw lines"
RECOGNIZE_LINES = "Recognize lines"
CANCEL_RECOGNITION = "Cancel recognition"
FINISH_LINE = "Finish line"
DOWNLOAD_MODEL = "Download model"
NEEDS_MEASURED_SCALE = (
    "A hand-drawn line is in fragment_local_mm. Set a measured scale. "
    "A claimed resolution is not a calibration."
)
SHORT_BASELINE = "A baseline has at least 2 vertices."
NO_LINES = "Draw a line before recognizing it."
NO_POOL = "Rank joins before drawing a line."
ONE_FRAGMENT = "Recognize lines on one fragment."
CROP_PROGRESS = "Cropping the hand-drawn lines."
RECOGNIZE_PROGRESS = (
    "Recognizing the crops. A machine reading is an interpretation "
    "and is not validated."
)
FETCH_DECLINED = "The model stays unfetched."
FETCH_DONE = "The model file is in the cache. A fetch is not a reading."
CANCEL_REQUESTED = "Cancel requested. Recognition stops between lines."
RECOGNITION_CANCELLED = (
    "Recognition cancelled. A machine reading stays an interpretation."
)


def _finite_point(value: object) -> Point:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise TypeError("A vertex is an x and a y.")
    if len(value) != 2:
        raise ValueError("A vertex is an x and a y.")
    x_coord, y_coord = value
    if isinstance(x_coord, bool) or not isinstance(x_coord, int | float):
        raise TypeError("A vertex coordinate is a finite number.")
    if isinstance(y_coord, bool) or not isinstance(y_coord, int | float):
        raise TypeError("A vertex coordinate is a finite number.")
    x_number = float(x_coord)
    y_number = float(y_coord)
    if not math.isfinite(x_number) or not math.isfinite(y_number):
        raise ValueError("A vertex coordinate is a finite number.")
    return (x_number, y_number)


def _half_height(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError("Line half-height is a positive finite number of millimetres.")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("Line half-height is a positive finite number of millimetres.")
    return number


def band_region(baseline: Sequence[object], half_height_mm: float) -> tuple[Point, ...]:
    """A strip around ``baseline``. The width is ``2 * half_height_mm``."""
    if isinstance(baseline, str | bytes):
        raise TypeError("A baseline is ordered vertices.")
    points = tuple(_finite_point(vertex) for vertex in baseline)
    if len(points) < 2:
        raise ValueError(SHORT_BASELINE)
    height = _half_height(half_height_mm)
    start = points[0]
    end = points[-1]
    dx_coord = end[0] - start[0]
    dy_coord = end[1] - start[1]
    length = math.hypot(dx_coord, dy_coord)
    if length == 0.0:
        raise ValueError("A baseline has a positive length.")
    normal_x = -dy_coord / length * height
    normal_y = dx_coord / length * height
    positive = tuple(
        (x_coord + normal_x, y_coord + normal_y) for x_coord, y_coord in points
    )
    negative = tuple(
        (x_coord - normal_x, y_coord - normal_y)
        for x_coord, y_coord in reversed(points)
    )
    return positive + negative


def millimetres_to_source_pixels(
    points: Sequence[Point],
    translation: Point,
    pixels_per_mm: float,
) -> tuple[Point, ...]:
    """Invert ``rank_point_of_pixel`` for a measured scale.

    ``(x + 0.5) / pixels_per_mm + translation`` comes back to ``(x, y)``.
    """
    if isinstance(pixels_per_mm, bool) or not isinstance(pixels_per_mm, int | float):
        raise TypeError("pixels_per_mm is a positive finite number.")
    scale = float(pixels_per_mm)
    if scale <= 0 or not math.isfinite(scale):
        raise ValueError("pixels_per_mm is a positive finite number.")
    offset_x, offset_y = translation
    if not math.isfinite(offset_x) or not math.isfinite(offset_y):
        raise ValueError("The scale translation is a finite pair.")
    return tuple(
        (
            (x_coord - offset_x) * scale - 0.5,
            (y_coord - offset_y) * scale - 0.5,
        )
        for x_coord, y_coord in points
    )


@dataclass(frozen=True, slots=True)
class HandDrawnLine:
    """One operator stroke. The stored class is ``interpretation``.

    ``baseline_mm`` and ``region_mm`` are ``fragment_local_mm``.
    ``baseline_px`` and ``region_px`` are the same stroke in
    ``source_pixels``, for the existing line recognizer. The producer of
    the stored line is ``human``.
    """

    label: str
    fragment_id: uuid.UUID
    baseline_mm: tuple[Point, ...]
    region_mm: tuple[Point, ...]
    baseline_px: tuple[Point, ...]
    region_px: tuple[Point, ...]

    def supplied(self) -> SuppliedLine:
        """The source-pixel line ``recognize_lines`` crops."""
        return SuppliedLine(baseline=self.baseline_px, region=self.region_px)

    def __post_init__(self) -> None:
        if not isinstance(self.label, str) or self.label == "":
            raise ValueError("A fragment label is required.")
        if not isinstance(self.fragment_id, uuid.UUID):
            raise TypeError("fragment_id is a UUID.")
        if len(self.baseline_mm) < 2:
            raise ValueError(SHORT_BASELINE)
        if len(self.region_mm) < 3:
            raise ValueError("A region has at least 3 vertices.")
        if len(self.baseline_px) != len(self.baseline_mm):
            raise ValueError(
                "The source-pixel baseline matches the millimetre baseline."
            )
        if len(self.region_px) != len(self.region_mm):
            raise ValueError("The source-pixel region matches the millimetre region.")


def hand_drawn_line(
    *,
    label: str,
    fragment_id: uuid.UUID,
    baseline_mm: Sequence[object],
    half_height_mm: float,
    translation: Point,
    pixels_per_mm: float,
) -> HandDrawnLine:
    """Build one human line from a millimetre baseline and a measured scale."""
    if isinstance(baseline_mm, str | bytes):
        raise TypeError("A baseline is ordered vertices.")
    stored_baseline = tuple(_finite_point(vertex) for vertex in baseline_mm)
    region = band_region(stored_baseline, half_height_mm)
    return HandDrawnLine(
        label=label,
        fragment_id=fragment_id,
        baseline_mm=stored_baseline,
        region_mm=region,
        baseline_px=millimetres_to_source_pixels(
            stored_baseline, translation, pixels_per_mm
        ),
        region_px=millimetres_to_source_pixels(region, translation, pixels_per_mm),
    )


def recognize_params(
    *,
    image_path: Path,
    lines: Sequence[HandDrawnLine],
    foreground_threshold: int,
    pixels_per_mm: float,
    uncertainty: float,
    operator_id: str,
    session_id: str,
    model_path: Path,
    code_version: str,
    recorded_at: str,
    derivative_dir: Path,
    script: str,
    language: str,
    project_id: uuid.UUID,
) -> dict[str, Any]:
    """Worker params for one fragment. The geometry is ``source_pixels``."""
    if not lines:
        raise ValueError(NO_LINES)
    labels = {line.label for line in lines}
    fragments = {line.fragment_id for line in lines}
    if len(labels) != 1 or len(fragments) != 1:
        raise ValueError(ONE_FRAGMENT)
    if isinstance(foreground_threshold, bool) or not isinstance(
        foreground_threshold, int
    ):
        raise TypeError("foreground_threshold is an integer from 0 through 255.")
    return {
        "code_version": code_version,
        "derivative_dir": str(derivative_dir),
        "foreground_threshold": foreground_threshold,
        "geometry": {
            "lines": [
                {
                    "baseline": [list(point) for point in line.baseline_px],
                    "region": [list(point) for point in line.region_px],
                }
                for line in lines
            ]
        },
        "label": lines[0].label,
        "language": language,
        "model": str(model_path),
        "operator_id": operator_id,
        "path": str(image_path),
        "pixels_per_mm": pixels_per_mm,
        "recorded_at": recorded_at,
        "project_id": str(project_id),
        "script": script,
        "session_id": session_id,
        "uncertainty": uncertainty,
    }


def commit_line_records(store: ProjectStore, records: Sequence[object]) -> None:
    """Insert a recognize result. The same id and bytes are a no-op.

    A second insert of different bytes is refused. Nothing is updated
    or deleted.
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("Line recognition is written into a ProjectStore.")
    for record in records:
        if isinstance(record, CoordinateFrame):
            store.insert(
                "coordinate_frame", {"id": record.id, **record.content_mapping()}
            )
        elif isinstance(record, TextLineHypothesis):
            _insert_line(store, record)
        elif isinstance(record, TextLineOrder):
            _insert_order(store, record)
        elif isinstance(record, ProvenanceEnvelope):
            store.insert(
                "provenance_envelope",
                {"id": record.id, **record.content_mapping()},
            )
        elif isinstance(record, AlgorithmRun):
            _insert_run(store, record)
        elif isinstance(record, ReadingHypothesis):
            _insert_reading(store, record)
        elif isinstance(record, GraphemeHypothesis):
            _insert_grapheme(store, record)
        elif isinstance(record, StatusEvent):
            store.insert(
                "status_event",
                {
                    "id": record.id,
                    "target_id": record.target_id,
                    "status": record.status,
                    "recorded_at": record.recorded_at,
                    "actor": record.actor,
                },
            )
        else:
            raise TypeError(
                f"{type(record).__name__} is not a line-recognition record."
            )


def _insert_line(store: ProjectStore, line: TextLineHypothesis) -> None:
    row: dict[str, object] = {
        "id": line.id,
        "fragment_id": line.fragment_id,
        "outline_revision_id": line.outline_revision_id,
        "frame_id": line.frame_id,
        "baseline": [list(point) for point in line.baseline],
        "region": [list(point) for point in line.region],
        "producer": line.producer,
        "epistemic_class": line.epistemic_class,
    }
    if line.run_id is not None:
        row["run_id"] = line.run_id
    if line.operator_id is not None:
        row["operator_id"] = line.operator_id
    if line.session_id is not None:
        row["session_id"] = line.session_id
    if line.provenance_id is not None:
        row["provenance_id"] = line.provenance_id
    store.insert("text_line_hypothesis", row)


def _insert_order(store: ProjectStore, order: TextLineOrder) -> None:
    row: dict[str, object] = {
        "id": order.id,
        "fragment_id": order.fragment_id,
        "order_alternatives": order.order_alternatives,
        "producer": order.producer,
        "epistemic_class": order.epistemic_class,
    }
    if order.run_id is not None:
        row["run_id"] = order.run_id
    if order.operator_id is not None:
        row["operator_id"] = order.operator_id
    if order.session_id is not None:
        row["session_id"] = order.session_id
    if order.provenance_id is not None:
        row["provenance_id"] = order.provenance_id
    store.insert("text_line_order", row)


def _insert_run(store: ProjectStore, run: AlgorithmRun) -> None:
    if store.fetch("algorithm_run", str(run.id)) is not None:
        return
    row: dict[str, object] = {
        "id": run.id,
        "provenance_id": run.provenance.id,
        "join_ids": list(run.join_ids),
        "assembly_ids": list(run.assembly_ids),
        "reading_ids": list(run.reading_ids),
        "line_ids": list(run.line_ids),
        "line_order_ids": list(run.line_order_ids),
        "status": run.status,
        "started_at": run.started_at,
    }
    if run.attempt_id is not None:
        row["attempt_id"] = run.attempt_id
    store.insert("algorithm_run", row)


def _insert_reading(store: ProjectStore, reading: ReadingHypothesis) -> None:
    row: dict[str, object] = {
        "id": reading.id,
        "anchor_id": reading.anchor_id,
        "grapheme_ids": list(reading.grapheme_ids),
        "script": reading.script,
        "language": reading.language,
        "producer": reading.producer,
        "epistemic_class": reading.epistemic_class,
    }
    if reading.run_id is not None:
        row["run_id"] = reading.run_id
    if reading.provenance_id is not None:
        row["provenance_id"] = reading.provenance_id
    if reading.operator_id is not None:
        row["operator_id"] = reading.operator_id
    if reading.session_id is not None:
        row["session_id"] = reading.session_id
    if reading.supersedes_id is not None:
        row["supersedes_id"] = reading.supersedes_id
    if reading.text_line_id is not None:
        row["text_line_id"] = reading.text_line_id
    store.insert("reading_hypothesis", row)


def _insert_grapheme(store: ProjectStore, grapheme: GraphemeHypothesis) -> None:
    row: dict[str, object] = {
        "id": grapheme.id,
        "reading_id": grapheme.reading_id,
        "text": grapheme.text,
        "text_status": grapheme.text_status,
        "epistemic_class": grapheme.epistemic_class,
        "ink_region_frame_id": grapheme.ink_region_frame_id,
        "ink_region": [list(point) for point in grapheme.ink_region],
        "producer": grapheme.producer,
        "position": grapheme.position,
    }
    if grapheme.run_id is not None:
        row["run_id"] = grapheme.run_id
    if grapheme.operator_id is not None:
        row["operator_id"] = grapheme.operator_id
    if grapheme.session_id is not None:
        row["session_id"] = grapheme.session_id
    store.insert("grapheme_hypothesis", row)
