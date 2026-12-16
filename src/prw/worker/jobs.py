"""Rank job for the worker process.

The job calls ``load_ranked_joins``, the same use case as ``prw rank`` and
the workbench. A cancel between stages returns the cancelled run and the
rows already produced. Pixel bytes stay in the child. This module imports
no PySide6, and it does not import Kraken or torch.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from prw.frames import CoordinateFrame
from prw.joins import JoinHypothesis, RigidTransform
from prw.provenance import AlgorithmRun, StatusEvent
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
