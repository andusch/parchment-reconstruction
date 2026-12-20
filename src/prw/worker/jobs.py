"""Rank, assemble, recognize, and export jobs for the worker process.

Rank calls ``load_ranked_joins``, the same use case as ``prw rank`` and
the workbench. Assemble calls ``run_assembly``. Recognize crops supplied
lines and runs ``greek_line_htr`` version 1 on each crop. Export calls
``export_bundle``, the same use case as ``prw export``. A cancel between
stages keeps the rows already produced. Pixel bytes stay in the child.
This module imports no PySide6. It does not import Kraken or torch until
a recognize job calls the predictor.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from prw.assembly_run import (
    AssemblyOutcome,
    AssemblyRequest,
    page_frame_for_request,
    run_assembly,
)
from prw.assembly_search import AssemblySearch, FailedAssemblySearch
from prw.assembly_view import (
    AssemblyRow,
    PageBounds,
    page_from_view,
    rows_for_search,
    rows_from_view,
    view_from_rows,
)
from prw.export import (
    CoverageMode,
    ExportError,
    ExportRequest,
    ExportResult,
    ExportType,
    HypothesisType,
    ScoreChannel,
    export_bundle,
    export_payload,
)
from prw.frames import CoordinateFrame
from prw.htr_lines import (
    LineHtrBatch,
    LineHtrCancelled,
    LineHtrFailed,
    LineHtrReading,
    LineHtrRequest,
    LineHtrStopped,
    parse_line_geometry,
    recognize_lines,
)
from prw.joins import JoinHypothesis, RigidTransform
from prw.provenance import AlgorithmRun, AssemblyContent, StatusEvent
from prw.readings_view import READING_NOTE, UNRANKED
from prw.recognize import require_htr_group, require_weight_path
from prw.review import (
    PoolImage,
    RankCancelled,
    RankRequest,
    ReviewEdge,
    ReviewFailure,
    ReviewFragment,
    ReviewSession,
    failure_line,
    load_ranked_joins,
)
from prw.schema import StoreError
from prw.store import SyncNotice
from prw.syncroot import current_platform

type RankEvent = Literal["result", "failure", "cancelled"]


@dataclass(frozen=True, slots=True)
class RankJob:
    """What one rank job finished with. ``session`` is set only on success."""

    event: RankEvent
    session: ReviewSession | None = None
    failure: ReviewFailure | None = None
    run: AlgorithmRun | None = None
    records: tuple[object, ...] = ()
    view: dict[str, Any] | None = None
    reason: str | None = None
    stage: str | None = None


def params_from_request(request: RankRequest) -> dict[str, Any]:
    """Job params. Paths are absolute. Image bytes are not included."""
    params: dict[str, Any] = {
        "code_version": request.code_version,
        "foreground_threshold": request.foreground_threshold,
        "images": [
            {"label": image.label, "path": str(image.path.resolve())}
            for image in request.images
        ],
        "minimum_edge_length_mm": request.minimum_edge_length_mm,
        "recorded_at": request.recorded_at,
    }
    if request.border_mount_treatment is not None:
        params["border_mount_treatment"] = request.border_mount_treatment
    if request.pixels_per_mm is not None:
        params["pixels_per_mm"] = request.pixels_per_mm
    if request.uncertainty is not None:
        params["uncertainty"] = request.uncertainty
    return params


def request_from_params(params: Mapping[str, Any]) -> RankRequest:
    """Build the rank request a worker job received."""
    if not isinstance(params, Mapping):
        raise TypeError("Rank params are an object.")
    images = params.get("images")
    if not isinstance(images, list) or not images:
        raise ValueError("A pool image is one label and one existing path.")
    pool: list[PoolImage] = []
    for item in images:
        if not isinstance(item, dict):
            raise TypeError("A pool image is a label and a path.")
        label = item.get("label")
        raw_path = item.get("path")
        if not isinstance(label, str) or not isinstance(raw_path, str):
            raise TypeError("A pool image is a label and a path.")
        pool.append(PoolImage(label=label, path=Path(raw_path)))
    threshold = params.get("foreground_threshold")
    if isinstance(threshold, bool) or not isinstance(threshold, int):
        raise TypeError("foreground_threshold is an integer from 0 through 255.")
    code_version = params.get("code_version")
    recorded_at = params.get("recorded_at")
    if not isinstance(code_version, str) or not isinstance(recorded_at, str):
        raise ValueError("code_version and recorded_at are required.")
    minimum = params.get("minimum_edge_length_mm", 0.0)
    if isinstance(minimum, bool) or not isinstance(minimum, int | float):
        raise TypeError("minimum_edge_length_mm is a number.")
    pixels = params.get("pixels_per_mm")
    uncertainty = params.get("uncertainty")
    if pixels is not None and (
        isinstance(pixels, bool) or not isinstance(pixels, int | float)
    ):
        raise TypeError("pixels_per_mm is a number.")
    if uncertainty is not None and (
        isinstance(uncertainty, bool) or not isinstance(uncertainty, int | float)
    ):
        raise TypeError("uncertainty is a number.")
    border = params.get("border_mount_treatment")
    if border is not None and not isinstance(border, str):
        raise TypeError("border_mount_treatment is omitted or a string.")
    return RankRequest(
        images=tuple(pool),
        foreground_threshold=threshold,
        pixels_per_mm=None if pixels is None else float(pixels),
        uncertainty=None if uncertainty is None else float(uncertainty),
        minimum_edge_length_mm=float(minimum),
        code_version=code_version,
        recorded_at=recorded_at,
        border_mount_treatment=border,
    )


def session_records(session: ReviewSession) -> tuple[object, ...]:
    """Codec records that rebuild the ranked list. Pixels are not included."""
    return (
        *session.joins(),
        *session.transforms(),
        *session.frames(),
        session.algorithm_run(),
        *session.status_events(),
    )


def session_view(session: ReviewSession) -> dict[str, Any]:
    """Labels and chords the list and the placement sketch read.

    This is a display projection of the session. It is not a new evidence
    type and it is not a stored schema.
    """
    return {
        "edges": [
            {
                "edge_id": str(item.edge_id),
                "epistemic_class": item.epistemic_class,
                "fragment_id": str(item.fragment_id),
                "geometry": [[x_coord, y_coord] for x_coord, y_coord in item.geometry],
            }
            for item in session.edges()
        ],
        "fragments": [
            {
                "epistemic_class": item.epistemic_class,
                "fragment_id": str(item.fragment_id),
                "label": item.label,
                "polygon": [[x_coord, y_coord] for x_coord, y_coord in item.polygon],
                "producer": item.producer,
            }
            for item in session.fragments()
        ],
    }


def rebuild_session(
    records: tuple[object, ...], view: Mapping[str, Any]
) -> ReviewSession:
    """Rebuild the ranked session from codec records and the display view."""
    joins = tuple(item for item in records if isinstance(item, JoinHypothesis))
    transforms = tuple(item for item in records if isinstance(item, RigidTransform))
    frames = tuple(item for item in records if isinstance(item, CoordinateFrame))
    runs = [item for item in records if isinstance(item, AlgorithmRun)]
    events = tuple(item for item in records if isinstance(item, StatusEvent))
    if len(runs) != 1:
        raise ValueError("A rank result has one algorithm run.")
    raw_fragments = view.get("fragments")
    raw_edges = view.get("edges")
    if not isinstance(raw_fragments, list) or not isinstance(raw_edges, list):
        raise ValueError("A rank view has fragments and edges.")
    fragments = tuple(_fragment_view(item) for item in raw_fragments)
    edges = tuple(_edge_view(item) for item in raw_edges)
    return ReviewSession(
        fragments=fragments,
        edges=edges,
        joins=joins,
        transforms=transforms,
        frames=frames,
        run=runs[0],
        proposed=events,
    )


def execute_rank(
    params: Mapping[str, Any],
    *,
    should_cancel: Callable[[], bool] | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> RankJob:
    """Run one rank. Cancel between stages keeps the partial rows."""
    request = request_from_params(params)
    outcome = load_ranked_joins(request, should_cancel=should_cancel, on_stage=on_stage)
    if isinstance(outcome, ReviewSession):
        return RankJob(
            event="result",
            session=outcome,
            records=session_records(outcome),
            view=session_view(outcome),
            run=outcome.algorithm_run(),
        )
    if isinstance(outcome, ReviewFailure):
        return RankJob(event="failure", failure=outcome, reason=failure_line(outcome))
    if isinstance(outcome, RankCancelled):
        return RankJob(
            event="cancelled",
            run=outcome.run,
            records=outcome.records,
            stage=outcome.stage,
        )
    raise TypeError("Rank returned an unknown record.")


def _fragment_view(item: object) -> ReviewFragment:
    if not isinstance(item, dict):
        raise TypeError("A rank view fragment is an object.")
    label = item.get("label")
    fragment_id = item.get("fragment_id")
    polygon = item.get("polygon")
    epistemic_class = item.get("epistemic_class")
    producer = item.get("producer")
    if (
        not isinstance(label, str)
        or not isinstance(fragment_id, str)
        or epistemic_class != "interpretation"
        or producer != "machine"
        or not isinstance(polygon, list)
    ):
        raise ValueError("A rank view fragment is a machine interpretation.")
    return ReviewFragment(
        label=label,
        fragment_id=_uuid(fragment_id),
        polygon=_points(polygon),
        epistemic_class="interpretation",
        producer="machine",
    )


def _edge_view(item: object) -> ReviewEdge:
    if not isinstance(item, dict):
        raise TypeError("A rank view edge is an object.")
    edge_id = item.get("edge_id")
    fragment_id = item.get("fragment_id")
    geometry = item.get("geometry")
    if item.get("epistemic_class") != "interpretation":
        raise ValueError("A chord's epistemic class is interpretation.")
    if (
        not isinstance(edge_id, str)
        or not isinstance(fragment_id, str)
        or not isinstance(geometry, list)
    ):
        raise ValueError("A rank view edge cites a fragment.")
    return ReviewEdge(
        edge_id=_uuid(edge_id),
        fragment_id=_uuid(fragment_id),
        geometry=_points(geometry),
        epistemic_class="interpretation",
    )


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ValueError("A rank view id is a UUID.") from exc


@dataclass(frozen=True, slots=True)
class AssembleJob:
    """What one assemble job finished with.

    ``rows`` is the physical order. Empty rows are a completed search that
    kept nothing. A failure has no placement. Rank 1 is not the page.
    """

    event: RankEvent
    rows: tuple[AssemblyRow, ...] = ()
    page: PageBounds | None = None
    records: tuple[object, ...] = ()
    view: dict[str, Any] | None = None
    run: AlgorithmRun | None = None
    reason: str | None = None
    stage: str | None = None

    def assembly_ids(self) -> tuple[uuid.UUID, ...]:
        """Assembly ids in rank order. Empty when the search did not finish."""
        return tuple(row.assembly_id for row in self.rows)


def params_from_assembly(request: AssemblyRequest) -> dict[str, Any]:
    """Job params. Paths are absolute. Image bytes are not included."""
    params: dict[str, Any] = {
        "code_version": request.code_version,
        "foreground_threshold": request.foreground_threshold,
        "images": [
            {"label": label, "path": str(path.resolve())}
            for path, label in request.images
        ],
        "max_height_mm": request.max_height_mm,
        "max_width_mm": request.max_width_mm,
        "min_height_mm": request.min_height_mm,
        "min_width_mm": request.min_width_mm,
        "minimum_edge_length_mm": request.minimum_edge_length_mm,
        "n": request.n,
        "pixels_per_mm": request.pixels_per_mm,
        "refuse_message": request.refuse_message,
        "rotation_tolerance_radians": request.rotation_tolerance_radians,
        "translation_tolerance_mm": request.translation_tolerance_mm,
        "uncertainty": request.uncertainty,
    }
    if request.border_mount_treatment is not None:
        params["border_mount_treatment"] = request.border_mount_treatment
    if request.claimed_ppi is not None:
        params["claimed_ppi"] = request.claimed_ppi
    if request.enclosed_background_treatment is not None:
        params["enclosed_background_treatment"] = request.enclosed_background_treatment
    return params


def assembly_request_from_params(params: Mapping[str, Any]) -> AssemblyRequest:
    """Build the assembly request a worker job received."""
    if not isinstance(params, Mapping):
        raise TypeError("Assemble params are an object.")
    images = params.get("images")
    if not isinstance(images, list) or not images:
        raise ValueError("A pool image is one label and one existing path.")
    pool: list[tuple[Path, str]] = []
    for item in images:
        if not isinstance(item, dict):
            raise TypeError("A pool image is a label and a path.")
        label = item.get("label")
        raw_path = item.get("path")
        if not isinstance(label, str) or not isinstance(raw_path, str):
            raise TypeError("A pool image is a label and a path.")
        pool.append((Path(raw_path), label))
    threshold = params.get("foreground_threshold")
    if isinstance(threshold, bool) or not isinstance(threshold, int):
        raise TypeError("foreground_threshold is an integer from 0 through 255.")
    code_version = params.get("code_version")
    refuse = params.get("refuse_message")
    if not isinstance(code_version, str) or not isinstance(refuse, str):
        raise ValueError("code_version and refuse_message are required.")
    return AssemblyRequest(
        images=tuple(pool),
        refuse_message=refuse,
        foreground_threshold=threshold,
        code_version=code_version,
        pixels_per_mm=_optional_number(params.get("pixels_per_mm"), "pixels_per_mm"),
        uncertainty=_optional_number(params.get("uncertainty"), "uncertainty"),
        claimed_ppi=_optional_number(params.get("claimed_ppi"), "claimed_ppi"),
        minimum_edge_length_mm=_required_number(
            params.get("minimum_edge_length_mm", 0.0),
            "minimum_edge_length_mm",
        ),
        enclosed_background_treatment=_optional_text(
            params.get("enclosed_background_treatment")
        ),
        border_mount_treatment=_optional_text(params.get("border_mount_treatment")),
        n=_optional_int(params.get("n")),
        translation_tolerance_mm=_optional_number(
            params.get("translation_tolerance_mm"),
            "translation_tolerance_mm",
        ),
        rotation_tolerance_radians=_optional_number(
            params.get("rotation_tolerance_radians"),
            "rotation_tolerance_radians",
        ),
        min_width_mm=_optional_number(params.get("min_width_mm"), "min_width_mm"),
        max_width_mm=_optional_number(params.get("max_width_mm"), "max_width_mm"),
        min_height_mm=_optional_number(params.get("min_height_mm"), "min_height_mm"),
        max_height_mm=_optional_number(params.get("max_height_mm"), "max_height_mm"),
    )


def validate_assembly_request(request: AssemblyRequest) -> None:
    """Refuse a search that cannot name a measured scale, a prior, and N."""
    if (request.pixels_per_mm is None) != (request.uncertainty is None):
        raise ValueError("pixels_per_mm and uncertainty are supplied together.")
    if request.pixels_per_mm is None or request.uncertainty is None:
        raise ValueError(
            "Assembly search needs a measured scale: "
            "pixels_per_mm and uncertainty together."
        )
    if request.claimed_ppi is not None:
        raise ValueError("A claimed resolution does not populate calibration.")
    if isinstance(request.n, bool) or not isinstance(request.n, int) or request.n < 1:
        raise ValueError("N is an integer greater than or equal to 1.")
    translation = request.translation_tolerance_mm
    rotation = request.rotation_tolerance_radians
    if translation is None or translation < 0:
        raise ValueError("translation_tolerance_mm is zero or positive.")
    if rotation is None or rotation < 0:
        raise ValueError("rotation_tolerance_radians is zero or positive.")
    if page_frame_for_request(request) is None:
        raise ValueError(
            "A page-size prior needs minimum and maximum width and height."
        )


def execute_assemble(
    params: Mapping[str, Any],
    *,
    should_cancel: Callable[[], bool] | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> AssembleJob:
    """Run one assembly search. Cancel before or after the search keeps nothing."""
    if on_stage is not None:
        on_stage("assemble")
    if should_cancel is not None and should_cancel():
        return AssembleJob(event="cancelled", stage="assemble", reason="cancelled")
    request = assembly_request_from_params(params)
    validate_assembly_request(request)
    outcome = run_assembly(request)
    if should_cancel is not None and should_cancel():
        return AssembleJob(event="cancelled", stage="assemble", reason="cancelled")
    return _assemble_job(request, outcome)


def assemble_job_from_view(
    records: tuple[object, ...], view: Mapping[str, Any]
) -> AssembleJob:
    """Rebuild an assemble result from codec records and the display view."""
    rows = rows_from_view(view)
    page = page_from_view(view)
    ids = tuple(item.id for item in records if isinstance(item, AssemblyContent))
    if ids != tuple(row.assembly_id for row in rows):
        raise ValueError("Assembly records follow the physical order.")
    runs = [item for item in records if isinstance(item, AlgorithmRun)]
    return AssembleJob(
        event="result",
        rows=rows,
        page=page,
        records=records,
        view=dict(view),
        run=runs[0] if len(runs) == 1 else None,
    )


def _assemble_job(request: AssemblyRequest, outcome: object) -> AssembleJob:
    if not isinstance(outcome, AssemblyOutcome):
        raise TypeError("Assembly search returned an unknown record.")
    if outcome.stop is not None:
        return AssembleJob(
            event="failure",
            reason=(
                f"{type(outcome.stop).__name__}: "
                "the assembly search stopped before a placement."
            ),
        )
    result = outcome.search
    if isinstance(result, FailedAssemblySearch):
        return AssembleJob(
            event="failure",
            reason=f"FailedAssemblySearch: {result.run.id}",
            run=result.run,
        )
    if not isinstance(result, AssemblySearch) or outcome.inputs is None:
        return AssembleJob(
            event="failure",
            reason="A missing page frame emits no placement.",
        )
    framed = page_frame_for_request(request)
    if framed is None:
        return AssembleJob(
            event="failure",
            reason="A missing page frame emits no placement.",
        )
    page, frame = framed
    rows = rows_for_search(result, outcome.inputs.outlines, page)
    bounds = PageBounds(
        min_width_mm=page.min_width_mm,
        max_width_mm=page.max_width_mm,
        min_height_mm=page.min_height_mm,
        max_height_mm=page.max_height_mm,
    )
    by_id = {item.id: item for item in result.assemblies}
    pairwise = outcome.inputs.joins
    records: tuple[object, ...] = (
        *tuple(by_id[row.assembly_id] for row in rows),
        *result.poses,
        page,
        frame,
        result.run,
        *result.proposed,
        *result.contested,
        *pairwise.joins,
        *pairwise.proposed,
    )
    return AssembleJob(
        event="result",
        rows=rows,
        page=bounds,
        records=records,
        view=view_from_rows(rows, bounds),
        run=result.run,
    )


def _optional_number(value: object, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{label} is a number.")
    return float(value)


def _required_number(value: object, label: str) -> float:
    number = _optional_number(value, label)
    if number is None:
        raise TypeError(f"{label} is a number.")
    return number


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("N is an integer greater than or equal to 1.")
    return value


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("An optional assembly field is a string.")
    return value


def _points(value: list[object]) -> tuple[tuple[float, float], ...]:
    points: list[tuple[float, float]] = []
    for item in value:
        if (
            not isinstance(item, list)
            or len(item) != 2
            or isinstance(item[0], bool)
            or isinstance(item[1], bool)
            or not isinstance(item[0], int | float)
            or not isinstance(item[1], int | float)
        ):
            raise ValueError("A polygon point is two numbers.")
        points.append((float(item[0]), float(item[1])))
    return tuple(points)


type RecognizeEvent = Literal["result", "failure", "cancelled"]


@dataclass(frozen=True, slots=True)
class RecognizeJob:
    """What one recognize job finished with."""

    event: RecognizeEvent
    records: tuple[object, ...] = ()
    view: dict[str, Any] | None = None
    reason: str | None = None
    stage: str | None = None
    run: AlgorithmRun | None = None


def execute_recognize(
    params: Mapping[str, Any],
    *,
    should_cancel: Callable[[], bool] | None = None,
    on_stage: Callable[[str], None] | None = None,
    predict: Callable[[bytes, Path], str] | None = None,
    runtime_version: str | None = None,
) -> RecognizeJob:
    """Crop supplied lines and recognize each crop.

    ``predict`` and ``runtime_version`` are the test seam. The worker
    process leaves both unset and calls the installed Kraken runtime.
    """
    request = recognize_request_from_params(params, runtime_version=runtime_version)
    if request.runtime_version == "":
        version = require_htr_group()
        request = replace_runtime(request, version)
    chosen = predict if predict is not None else _default_predictor()
    outcome = recognize_lines(
        request,
        chosen,
        should_cancel=should_cancel,
        on_stage=on_stage,
    )
    return _recognize_job(outcome)


def recognize_request_from_params(
    params: Mapping[str, Any],
    *,
    runtime_version: str | None,
) -> LineHtrRequest:
    """Build the recognize request a worker job received. Bytes stay on disk."""
    if not isinstance(params, Mapping):
        raise TypeError("Recognize params are an object.")
    path = _required_text(params.get("path"), "path")
    model = _required_text(params.get("model"), "model")
    label = _required_text(params.get("label"), "label")
    code_version = _required_text(params.get("code_version"), "code_version")
    recorded_at = _required_text(params.get("recorded_at"), "recorded_at")
    operator_id = _required_text(params.get("operator_id"), "operator_id")
    session_id = _required_text(params.get("session_id"), "session_id")
    derivative = _required_text(params.get("derivative_dir"), "derivative_dir")
    script = params.get("script", "Grek")
    language = params.get("language", "grc")
    if not isinstance(script, str) or not isinstance(language, str):
        raise TypeError("script and language are strings.")
    threshold = params.get("foreground_threshold")
    if isinstance(threshold, bool) or not isinstance(threshold, int):
        raise TypeError("foreground_threshold is an integer from 0 through 255.")
    pixels = _required_number(params.get("pixels_per_mm"), "pixels_per_mm")
    uncertainty = _required_number(params.get("uncertainty"), "uncertainty")
    expected = params.get("expected_hash")
    if expected is not None and not isinstance(expected, str):
        raise TypeError("expected_hash is omitted or a string.")
    image = Path(path)
    if not image.is_file():
        raise ValueError(f"{image} is not a source image.")
    weight_path = require_weight_path(Path(model))
    lines = parse_line_geometry(params.get("geometry"))
    return LineHtrRequest(
        presented=image.read_bytes(),
        label=label,
        lines=lines,
        foreground_threshold=threshold,
        pixels_per_mm=pixels,
        uncertainty=uncertainty,
        operator_id=operator_id,
        session_id=session_id,
        weight_bytes=weight_path.read_bytes(),
        model_path=weight_path,
        code_version=code_version,
        runtime_version="" if runtime_version is None else runtime_version,
        recorded_at=recorded_at,
        derivative_dir=Path(derivative),
        script=script,
        language=language,
        expected_hash=expected,
        project_id=_optional_project_id(params.get("project_id")),
    )


def _optional_project_id(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    if not isinstance(value, str) or value == "":
        raise TypeError("project_id is omitted or a UUID.")
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ValueError("project_id is a UUID.") from exc


def replace_runtime(request: LineHtrRequest, runtime_version: str) -> LineHtrRequest:
    """Return ``request`` with the installed runtime version filled in."""
    return LineHtrRequest(
        presented=request.presented,
        label=request.label,
        lines=request.lines,
        foreground_threshold=request.foreground_threshold,
        pixels_per_mm=request.pixels_per_mm,
        uncertainty=request.uncertainty,
        operator_id=request.operator_id,
        session_id=request.session_id,
        weight_bytes=request.weight_bytes,
        model_path=request.model_path,
        code_version=request.code_version,
        runtime_version=runtime_version,
        recorded_at=request.recorded_at,
        derivative_dir=request.derivative_dir,
        script=request.script,
        language=request.language,
        expected_hash=request.expected_hash,
        project_id=request.project_id,
    )


def _default_predictor() -> Callable[[bytes, Path], str]:
    from prw.recognize import predict_line_text

    return predict_line_text


def _required_text(value: object, label: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{label} is required.")
    return value


def _recognize_job(outcome: object) -> RecognizeJob:
    if isinstance(outcome, LineHtrBatch):
        return RecognizeJob(
            event="result",
            records=outcome.records(),
            view=_recognize_view(outcome),
            run=outcome.readings[0].run,
        )
    if isinstance(outcome, LineHtrCancelled):
        return RecognizeJob(
            event="cancelled",
            records=(*outcome.lines, *_stored_reading_records(outcome.readings)),
            stage=outcome.stage,
            run=outcome.readings[-1].run if outcome.readings else None,
        )
    if isinstance(outcome, LineHtrFailed):
        return RecognizeJob(
            event="failure",
            records=(
                outcome.run,
                *outcome.lines,
                *_stored_reading_records(outcome.readings),
            ),
            reason=outcome.detail,
            run=outcome.run,
        )
    if isinstance(outcome, LineHtrStopped):
        return RecognizeJob(
            event="failure",
            reason=f"{type(outcome.stop).__name__}: the source was not recognized.",
        )
    raise TypeError("Recognize returned an unknown record.")


def _stored_reading_records(
    readings: tuple[LineHtrReading, ...],
) -> tuple[object, ...]:
    found: list[object] = []
    for item in readings:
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


def _recognize_view(batch: LineHtrBatch) -> dict[str, Any]:
    """Derivative hashes and the model label. A derivative is not a source."""
    return {
        "banner": READING_NOTE,
        "derivatives": [
            {
                "line_id": str(item.derivative.line_id),
                "model_hash": item.derivative.model_hash,
                "output_hash": item.derivative.output_hash,
                "parameter_hash": item.derivative.parameter_hash,
                "source_hash": item.derivative.source_hash,
            }
            for item in batch.readings
        ],
        "model_label": batch.model_label,
        "ranking": UNRANKED,
    }


@dataclass(frozen=True, slots=True)
class ExportJob:
    """What one export job finished with. Payloads stay on disk."""

    event: RankEvent
    view: dict[str, Any] | None = None
    reason: str | None = None
    stage: str | None = None


def params_from_export(request: ExportRequest) -> dict[str, Any]:
    """Job params. Paths are absolute. Bundle bytes are not included."""
    params: dict[str, Any] = {
        "coverage": request.coverage,
        "dry_run": request.dry_run,
        "export_type": request.export_type,
        "include_actor_strings": request.include_actor_strings,
        "out": str(request.out.resolve()),
        "project": str(request.project.resolve()),
    }
    if request.hypothesis_type is not None:
        params["hypothesis_type"] = request.hypothesis_type
    if request.channel is not None:
        params["channel"] = request.channel
    if request.top_n is not None:
        params["top_n"] = request.top_n
    return params


def export_request_from_params(params: Mapping[str, Any]) -> ExportRequest:
    """Build the export request a worker job received."""
    if not isinstance(params, Mapping):
        raise TypeError("Export params are an object.")
    project = _required_text(params.get("project"), "project")
    out = _required_text(params.get("out"), "out")
    raw_type = params.get("export_type", "metadata-only")
    raw_coverage = params.get("coverage", "all")
    export_type = _export_type(raw_type)
    coverage = _coverage_mode(raw_coverage)
    include_actors = params.get("include_actor_strings", False)
    dry_run = params.get("dry_run", False)
    if not isinstance(include_actors, bool) or not isinstance(dry_run, bool):
        raise TypeError("include_actor_strings and dry_run are booleans.")
    hypothesis_type = _hypothesis_type(params.get("hypothesis_type"))
    channel = _score_channel(params.get("channel"))
    top_n = params.get("top_n")
    if top_n is not None and (isinstance(top_n, bool) or not isinstance(top_n, int)):
        raise TypeError("top_n is an integer.")
    return ExportRequest(
        project=Path(project),
        out=Path(out),
        export_type=export_type,
        coverage=coverage,
        hypothesis_type=hypothesis_type,
        channel=channel,
        top_n=top_n,
        include_actor_strings=include_actors,
        dry_run=dry_run,
    )


def _export_type(value: object) -> ExportType:
    if value == "metadata-only" or value == "audit":
        return value
    raise ValueError("Export type is metadata-only or audit.")


def _coverage_mode(value: object) -> CoverageMode:
    if value == "all" or value == "top-n":
        return value
    raise ValueError("Coverage is all or top-n.")


def _hypothesis_type(value: object) -> HypothesisType | None:
    if value is None:
        return None
    if value == "join" or value == "assembly" or value == "reading":
        return value
    raise ValueError("hypothesis_type is join, assembly, or reading.")


def _score_channel(value: object) -> ScoreChannel | None:
    if value is None:
        return None
    if value == "physical" or value == "htr" or value == "language":
        return value
    raise ValueError("channel is physical, htr, or language.")


def execute_export(
    params: Mapping[str, Any],
    *,
    should_cancel: Callable[[], bool] | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> ExportJob:
    """Plan or write one bundle. Cancel before the write keeps nothing."""
    if on_stage is not None:
        on_stage("export")
    if should_cancel is not None and should_cancel():
        return ExportJob(event="cancelled", stage="export", reason="cancelled")
    request = export_request_from_params(params)
    try:
        result = export_bundle(
            request,
            home=Path.home(),
            env=os.environ,
            platform=current_platform(),
        )
    except (ExportError, StoreError, OSError, ValueError, RecursionError) as exc:
        return ExportJob(event="failure", reason=str(exc))
    return ExportJob(event="result", view=_export_view(result))


def export_job_from_view(view: Mapping[str, Any]) -> ExportJob:
    """Rebuild an export result from the display view. Bytes stay on disk."""
    if not isinstance(view, Mapping):
        raise TypeError("An export view is an object.")
    return ExportJob(event="result", view=dict(view))


def _export_view(result: ExportResult) -> dict[str, Any]:
    payload = export_payload(result)
    payload["sync"] = [
        {
            "message": item.message,
            "path": item.path,
            "provider": item.provider,
            "role": item.role,
        }
        for item in result.notices
        if isinstance(item, SyncNotice)
    ]
    return payload
