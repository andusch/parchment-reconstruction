"""Assemble from the joins, outlines, scale, and decisions a project stores.

``prw assemble --project`` reads the stored evidence instead of recomputing
joins from images. Rejected and invalidated joins are excluded. Accepted and
deferred joins remain hypotheses. The assembly run, assemblies, poses,
screening events, and a proposed status event per stored assembly are
persisted, so ``prw decide`` can accept, reject, or defer a stored assembly.

When the project has no measured scale, the command reports that clearly and
stores no placement. Scale is never derived from header PPI, catalogue sizes,
or defaults.

This module does not import the benchmark generator or the recall writers,
and it does not read a BenchmarkLabel store.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from prw.assemblies import assembly_store_row, transform_store_row
from prw.assembly_search import (
    AssemblySearch,
    AssemblySearchLog,
    FailedAssemblySearch,
    FragmentOutline,
)
from prw.frames import CoordinateFrame, PageFrame
from prw.identity import content_id
from prw.joins import JoinHypothesis, RigidTransform
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.provenance import (
    AlgorithmRun,
    ProvenanceEnvelope,
    Score,
    StatusEvent,
)
from prw.scale import CalibrationObservation
from prw.schema import StoreError
from prw.store import ProjectStore

_REJECTED = frozenset({"rejected", "rejected-via-ValidationDecision", "invalidated"})


class MissingScaleError(ValueError):
    """The project has no measured scale. No placement is stored."""


@dataclass(frozen=True, slots=True)
class StoredAssemblyInputs:
    """The stored evidence one assembly search runs on."""

    joins: tuple[JoinHypothesis, ...]
    transforms: tuple[RigidTransform, ...]
    runs: tuple[AlgorithmRun, ...]
    events: tuple[StatusEvent, ...]
    outlines: tuple[FragmentOutline, ...]


def _row_uuid(row: dict[str, object], field: str) -> uuid.UUID:
    value = row.get(field)
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        raise StoreError(f"A stored row field {field} is a UUID.")
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise StoreError(f"A stored row field {field} is a UUID.") from exc


def _row_uuid_or_none(row: dict[str, object], field: str) -> uuid.UUID | None:
    if field not in row:
        return None
    return _row_uuid(row, field)


def _row_str(row: dict[str, object], field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str):
        raise StoreError(f"A stored row field {field} is text.")
    return value


def _row_float(row: dict[str, object], field: str) -> float:
    value = row.get(field)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise StoreError(f"A stored row field {field} is a number.")
    return float(value)


def _row_str_or_none(row: dict[str, object], field: str) -> str | None:
    if field not in row:
        return None
    return _row_str(row, field)


def _score_channel(value: object) -> Literal["physical", "htr", "language"]:
    if value == "physical":
        return "physical"
    if value == "htr":
        return "htr"
    if value == "language":
        return "language"
    raise StoreError("A stored join score channel is unknown.")


def _score_hypothesis_type(value: object) -> Literal["join", "assembly", "reading"]:
    if value == "join":
        return "join"
    if value == "assembly":
        return "assembly"
    if value == "reading":
        return "reading"
    raise StoreError("A stored join score hypothesis type is unknown.")


def _row_uuid_list(row: dict[str, object], field: str) -> tuple[uuid.UUID, ...]:
    value = row.get(field)
    if value is None:
        return ()
    if not isinstance(value, list):
        raise StoreError(f"A stored row field {field} is an array.")
    result: list[uuid.UUID] = []
    for item in value:
        if not isinstance(item, str):
            raise StoreError(f"A stored row field {field} is an array of UUIDs.")
        try:
            result.append(uuid.UUID(item))
        except ValueError as exc:
            raise StoreError(
                f"A stored row field {field} is an array of UUIDs."
            ) from exc
    return tuple(result)


def _load_envelope(store: ProjectStore, envelope_id: uuid.UUID) -> ProvenanceEnvelope:
    row = store.fetch("provenance_envelope", str(envelope_id))
    if row is None:
        raise StoreError("A cited provenance envelope is missing.")
    raw_blob = row.get("parameter_blob")
    if not isinstance(raw_blob, str):
        raise StoreError("A stored envelope parameter_blob is text.")
    parameters = json.loads(raw_blob)
    raw_seed = row.get("random_seed")
    random_seed: int | None = None
    if raw_seed is not None:
        if isinstance(raw_seed, bool) or not isinstance(raw_seed, int):
            raise StoreError("A stored envelope random_seed is an integer.")
        random_seed = raw_seed
    # store.fetch parses JSON columns; source_hashes comes back as a list.
    raw_hashes = row.get("source_hashes")
    hashes = json.loads(raw_hashes) if isinstance(raw_hashes, str) else raw_hashes
    if not isinstance(hashes, list):
        raise StoreError("A stored envelope source_hashes is an array.")
    return ProvenanceEnvelope.create(
        source_hashes=tuple(str(item) for item in hashes),
        parameters=parameters,
        algorithm_name=_row_str(row, "algorithm_name"),
        algorithm_version=_row_str(row, "algorithm_version"),
        code_version=_row_str(row, "code_version"),
        decoder_name=_row_str(row, "decoder_name"),
        decoder_version=_row_str(row, "decoder_version"),
        model_hash=_row_str(row, "model_hash"),
        random_seed=random_seed,
    )


def _load_run(store: ProjectStore, run_id: uuid.UUID) -> AlgorithmRun:
    row = store.fetch("algorithm_run", str(run_id))
    if row is None:
        raise StoreError("A cited algorithm run is missing.")
    envelope = _load_envelope(store, _row_uuid(row, "provenance_id"))
    attempt_id = _row_uuid_or_none(row, "attempt_id")
    status = _row_str(row, "status")
    if status not in ("completed", "cancelled", "failed"):
        raise StoreError("A stored run status is completed, cancelled, or failed.")
    return AlgorithmRun.create(
        envelope,
        status=status,  # type: ignore[arg-type]
        started_at=_row_str(row, "started_at"),
        attempt_id=attempt_id,
        join_ids=_row_uuid_list(row, "join_ids"),
        assembly_ids=_row_uuid_list(row, "assembly_ids"),
        reading_ids=_row_uuid_list(row, "reading_ids"),
        line_ids=_row_uuid_list(row, "line_ids"),
        line_order_ids=_row_uuid_list(row, "line_order_ids"),
    )


def _load_frame(store: ProjectStore, frame_id: uuid.UUID) -> CoordinateFrame:
    row = store.fetch("coordinate_frame", str(frame_id))
    if row is None:
        raise StoreError("A cited coordinate frame is missing.")
    origin = row.get("origin")
    if not isinstance(origin, list | tuple) or len(origin) != 2:
        raise StoreError("A stored frame origin is a coordinate pair.")
    establishing = _row_uuid_or_none(row, "establishing_outline_revision_id")
    kind = _row_str(row, "kind")
    if kind == "source_pixels":
        return CoordinateFrame.source_pixels(owner_id=_row_uuid(row, "owner_id"))
    if kind == "page_global_mm":
        return CoordinateFrame.page_global_mm(owner_id=_row_uuid(row, "owner_id"))
    if kind == "fragment_local_mm":
        if establishing is None:
            raise StoreError("A fragment_local_mm frame cites its outline.")
        return CoordinateFrame(
            kind="fragment_local_mm",
            origin_description=_row_str(row, "origin_description"),
            axis_x_direction=_row_str(row, "axis_x_direction"),
            axis_y_direction=_row_str(row, "axis_y_direction"),
            unit=_row_str(row, "unit"),  # type: ignore[arg-type]
            owner_id=_row_uuid(row, "owner_id"),
            origin=(float(origin[0]), float(origin[1])),
            establishing_outline_revision_id=establishing,
            id=_row_uuid(row, "id"),
        )
    raise StoreError("A stored frame kind is unknown.")


def _load_fragment(store: ProjectStore, fragment_id: uuid.UUID) -> Fragment:
    row = store.fetch("fragment", str(fragment_id))
    if row is None:
        raise StoreError("A cited fragment is missing.")
    return Fragment(
        project_id=_row_uuid(row, "project_id"),
        label=_row_str(row, "label"),
        identification_status=_row_str(row, "identification_status"),  # type: ignore[arg-type]
        id=_row_uuid(row, "id"),
    )


def _load_outline_revision(
    store: ProjectStore, outline_id: uuid.UUID
) -> FragmentOutlineRevision:
    row = store.fetch("fragment_outline_revision", str(outline_id))
    if row is None:
        raise StoreError("A cited outline revision is missing.")
    polygon_raw = row.get("polygon")
    if not isinstance(polygon_raw, list):
        raise StoreError("A stored outline polygon is an array.")
    polygon = tuple(
        (float(point[0]), float(point[1]))
        for point in polygon_raw
        if isinstance(point, list | tuple) and len(point) == 2
    )
    producer = _row_str(row, "producer")
    return FragmentOutlineRevision(
        fragment_id=_row_uuid(row, "fragment_id"),
        frame_id=_row_uuid(row, "frame_id"),
        polygon=polygon,
        producer=producer,  # type: ignore[arg-type]
        run_id=_row_uuid_or_none(row, "run_id"),
        epistemic_class="interpretation",
        provenance_id=_row_uuid_or_none(row, "provenance_id"),
        supersedes_id=_row_uuid_or_none(row, "supersedes_id"),
        id=_row_uuid(row, "id"),
        operator_id=_row_str_or_none(row, "operator_id"),
        session_id=_row_str_or_none(row, "session_id"),
    )


def _load_observation(
    store: ProjectStore, observation_id: uuid.UUID
) -> CalibrationObservation:
    row = store.fetch("calibration_observation", str(observation_id))
    if row is None:
        raise StoreError("A cited calibration observation is missing.")
    return CalibrationObservation(
        source_image_id=_row_uuid(row, "source_image_id"),
        producer=_row_str(row, "producer"),  # type: ignore[arg-type]
        epistemic_class="observed",
        pixels_per_mm=_row_float(row, "pixels_per_mm"),
        uncertainty=_row_float(row, "uncertainty"),
        evidence_description=_row_str(row, "evidence_description"),
        frame_id=_row_uuid(row, "frame_id"),
        transform_id=_row_uuid(row, "transform_id"),
        provenance_id=_row_uuid_or_none(row, "provenance_id"),
        id=_row_uuid(row, "id"),
    )


def _load_transform(store: ProjectStore, transform_id: uuid.UUID) -> RigidTransform:
    row = store.fetch("rigid_transform", str(transform_id))
    if row is None:
        raise StoreError("A cited rigid transform is missing.")
    return RigidTransform(
        from_frame_id=_row_uuid(row, "from_frame_id"),
        to_frame_id=_row_uuid(row, "to_frame_id"),
        rotation_radians=_row_float(row, "rotation_radians"),
        translation_x=_row_float(row, "translation_x"),
        translation_y=_row_float(row, "translation_y"),
        producer=_row_str(row, "producer"),  # type: ignore[arg-type]
        epistemic_class="hypothesis",
        provenance_id=_row_uuid_or_none(row, "provenance_id"),
        id=_row_uuid(row, "id"),
    )


def _load_join(store: ProjectStore, join_id: uuid.UUID) -> JoinHypothesis:
    row = store.fetch("join_hypothesis", str(join_id))
    if row is None:
        raise StoreError("A cited join is missing.")
    scores_raw = row.get("scores")
    if not isinstance(scores_raw, list):
        raise StoreError("A stored join scores is an array.")
    built: list[Score] = []
    for item in scores_raw:
        if not isinstance(item, dict):
            raise StoreError("A stored join score is an object.")
        channel = _score_channel(item.get("channel"))
        hypothesis_type = _score_hypothesis_type(item.get("hypothesis_type"))
        built.append(
            Score(
                value=float(item["value"]),
                run_id=uuid.UUID(str(item["run_id"])),
                channel=channel,
                hypothesis_type=hypothesis_type,
            )
        )
    scores = tuple(built)
    return JoinHypothesis(
        run_id=_row_uuid(row, "run_id"),
        fragment_a_id=_row_uuid(row, "fragment_a_id"),
        edge_a_id=_row_uuid(row, "edge_a_id"),
        fragment_b_id=_row_uuid(row, "fragment_b_id"),
        edge_b_id=_row_uuid(row, "edge_b_id"),
        transform_id=_row_uuid(row, "transform_id"),
        producer="machine",
        scores=scores,
        provenance_id=_row_uuid(row, "provenance_id"),
        epistemic_class="hypothesis",
        id=_row_uuid(row, "id"),
    )


def _load_status_events(store: ProjectStore) -> tuple[StatusEvent, ...]:
    events: list[StatusEvent] = []
    for row in store.list_rows("status_event"):
        events.append(
            StatusEvent(
                id=_row_uuid(row, "id"),
                target_id=_row_uuid(row, "target_id"),
                status=_row_str(row, "status"),  # type: ignore[arg-type]
                recorded_at=_row_str(row, "recorded_at"),
                actor=_row_str(row, "actor"),
            )
        )
    return tuple(events)


def _latest_status(events: Sequence[StatusEvent]) -> dict[uuid.UUID, str]:
    latest: dict[uuid.UUID, str] = {}
    for event in events:
        latest[event.target_id] = event.status
    return latest


def load_stored_inputs(store: ProjectStore) -> StoredAssemblyInputs:
    """Read joins, poses, runs, events, and millimetre outlines.

    Joins whose current status is rejected, rejected-via-ValidationDecision,
    or invalidated are excluded. Accepted and deferred joins remain
    hypotheses. A project with no measured scale raises
    ``MissingScaleError``; no placement is stored and scale is never derived
    from header PPI, catalogue sizes, or defaults.
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("Stored assembly inputs are read from a ProjectStore.")
    events = _load_status_events(store)
    status = _latest_status(events)
    observations = store.list_rows("calibration_observation")
    if not observations:
        raise MissingScaleError(
            "The project has no measured scale. No placement is stored. "
            "Scale is never derived from header PPI, catalogue sizes, or "
            "defaults."
        )
    joins: list[JoinHypothesis] = []
    transforms: list[RigidTransform] = []
    runs: dict[uuid.UUID, AlgorithmRun] = {}
    for row in store.list_rows("join_hypothesis"):
        join = _load_join(store, _row_uuid(row, "id"))
        current = status.get(join.id)
        if current is not None and current in _REJECTED:
            continue
        joins.append(join)
        transforms.append(_load_transform(store, join.transform_id))
        if join.run_id not in runs:
            runs[join.run_id] = _load_run(store, join.run_id)
    outlines: list[FragmentOutline] = []
    seen_fragments: set[uuid.UUID] = set()
    for row in store.list_rows("fragment_outline_revision"):
        outline = _load_outline_revision(store, _row_uuid(row, "id"))
        frame = _load_frame(store, outline.frame_id)
        if frame.kind != "fragment_local_mm":
            continue
        fragment = _load_fragment(store, outline.fragment_id)
        if fragment.id in seen_fragments:
            continue
        observation_row = _find_observation_for_fragment(
            store, observations, fragment.id, frame
        )
        if observation_row is None:
            continue
        observation = _load_observation(store, _row_uuid(observation_row, "id"))
        outlines.append(
            FragmentOutline(
                fragment=fragment,
                frame=frame,
                outline=outline,
                observation=observation,
            )
        )
        seen_fragments.add(fragment.id)
    return StoredAssemblyInputs(
        joins=tuple(joins),
        transforms=tuple(transforms),
        runs=tuple(runs.values()),
        events=events,
        outlines=tuple(outlines),
    )


def _find_observation_for_fragment(
    store: ProjectStore,
    observations: Sequence[dict[str, object]],
    fragment_id: uuid.UUID,
    frame: CoordinateFrame,
) -> dict[str, object] | None:
    """Find the calibration observation that established this mm frame."""
    for row in observations:
        transform_id = _row_uuid_or_none(row, "transform_id")
        if transform_id is None:
            continue
        transform_row = store.fetch("calibration_transform", str(transform_id))
        if transform_row is None:
            continue
        if _row_uuid_or_none(transform_row, "to_frame_id") == frame.id:
            return row
    return None


def run_stored_assembly(
    store: ProjectStore,
    *,
    n: int | None,
    translation_tolerance_mm: float | None,
    rotation_tolerance_radians: float | None,
    min_width_mm: float | None,
    max_width_mm: float | None,
    min_height_mm: float | None,
    max_height_mm: float | None,
    code_version: str,
    recorded_at: str,
) -> AssemblySearch | FailedAssemblySearch:
    """Run the assembly search on stored evidence and persist the result.

    The page frame bounds and tolerances are caller-supplied assembly search
    parameters. The joins, outlines, and scale come from the project store.
    """
    inputs = load_stored_inputs(store)
    bounds = (min_width_mm, max_width_mm, min_height_mm, max_height_mm)
    if any(bound is None for bound in bounds):
        raise ValueError("A stored assembly cites the page frame bounds.")
    page_owner = content_id(
        {
            "kind": "cli-page",
            "bounds": (
                float(min_width_mm),  # type: ignore[arg-type]
                float(max_width_mm),  # type: ignore[arg-type]
                float(min_height_mm),  # type: ignore[arg-type]
                float(max_height_mm),  # type: ignore[arg-type]
            ),
        }
    )
    page_coordinate_frame = CoordinateFrame.page_global_mm(owner_id=page_owner)
    page = PageFrame.create(
        page_coordinate_frame,
        min_width_mm=min_width_mm,
        max_width_mm=max_width_mm,
        min_height_mm=min_height_mm,
        max_height_mm=max_height_mm,
    )
    result = AssemblySearchLog().search(
        inputs.joins,
        inputs.transforms,
        inputs.runs,
        inputs.events,
        inputs.outlines,
        page,
        page_coordinate_frame,
        n=n,
        translation_tolerance_mm=translation_tolerance_mm,
        rotation_tolerance_radians=rotation_tolerance_radians,
        code_version=code_version,
        recorded_at=recorded_at,
    )
    if isinstance(result, AssemblySearch):
        write_stored_assembly(store, result, page, page_coordinate_frame)
    return result


def write_stored_assembly(
    store: ProjectStore,
    result: AssemblySearch,
    page: PageFrame,
    page_frame: CoordinateFrame,
) -> None:
    """Persist the assembly run, assemblies, poses, screening, and status.

    Each stored assembly receives a proposed status event in the same write,
    so ``prw decide`` can accept, reject, or defer it.
    """
    store.insert("coordinate_frame", _frame_row(page_frame))
    store.insert("page_frame", _page_frame_row(page))
    envelope = result.run.provenance
    store.insert(
        "provenance_envelope",
        {"id": envelope.id, **envelope.content_mapping()},
    )
    run_row: dict[str, object] = {
        "id": result.run.id,
        "provenance_id": envelope.id,
        "join_ids": list(result.run.join_ids),
        "assembly_ids": list(result.run.assembly_ids),
        "reading_ids": list(result.run.reading_ids),
        "line_ids": list(result.run.line_ids),
        "line_order_ids": list(result.run.line_order_ids),
        "status": result.run.status,
        "started_at": result.run.started_at,
    }
    if result.run.attempt_id is not None:
        run_row["attempt_id"] = result.run.attempt_id
    store.insert("algorithm_run", run_row)
    for pose in result.poses:
        store.insert("rigid_transform", transform_store_row(pose))
    for assembly in result.assemblies:
        store.insert("assembly_hypothesis", assembly_store_row(assembly))
    for screening in result.screening:
        store.insert(
            "screening_event",
            {
                "id": screening.id,
                "hypothesis_id": screening.hypothesis_id,
                "gate": screening.gate,
                "outcome": screening.outcome,
                "run_id": screening.run_id,
            },
        )
    for status_event in (*result.proposed, *result.contested):
        store.insert(
            "status_event",
            {
                "id": status_event.id,
                "target_id": status_event.target_id,
                "status": status_event.status,
                "recorded_at": status_event.recorded_at,
                "actor": status_event.actor,
            },
        )


def _frame_row(frame: CoordinateFrame) -> dict[str, object]:
    row: dict[str, object] = {
        "id": frame.id,
        **frame.content_mapping(),
    }
    return row


def _page_frame_row(page: PageFrame) -> dict[str, object]:
    return {"id": page.id, **page.content_mapping()}
