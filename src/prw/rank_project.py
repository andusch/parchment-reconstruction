"""Write one rank session into an open project.

The rank command and the workbench call this after the in-memory session
exists. Nothing here ranks, opens a project, or imports Qt. A repeated
write of the same content-derived row keeps the first row. ``started_at``
is not part of a run id, so a later rank with the same inputs does not
replace that timestamp. Validation decisions and status events append.
Each cited source is read, checked against the recorded hash, and stored
under ``originals/`` by content hash. A checksum mismatch is refused.

``write_source_images`` records one ``source_image`` row per imported
image. The media type comes from ``prw.ingest``. A TIFF row keeps the
existing header path: dimensions and the photometric color-space label
come from ``prw.lossless_tiff`` without a pixel decode. A PNG or JPEG row
takes its dimensions from ``prw.pillow_raster``, which decodes the pixels
so a row is never written for bytes no pixel command can read, and its
``color_space`` is the truthful label of the decoded Pillow mode: ``1``
is ``Bilevel``, ``L`` is ``Grayscale``, ``LA`` is ``GrayscaleAlpha``,
``I;16`` is ``Grayscale16``, ``P`` is ``Palette``, ``RGB`` is ``RGB``,
and ``RGBA`` is ``RGBAlpha``. The label describes the stored mode. It is
not a color measurement and not a calibration.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from prw.frames import CoordinateFrame
from prw.identity import hash_value
from prw.ingest import MAX_INPUT_BYTES, content_hash_id, sniff_media_type
from prw.joins import EdgeArc, JoinHypothesis, RigidTransform
from prw.lossless_tiff import TiffDecodeFailure, read_tiff_header
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.pairwise_join import FragmentChords
from prw.pillow_raster import (
    RasterDecodeFailure,
    read_pillow_header,
    read_pillow_raster,
)
from prw.provenance import AlgorithmRun, ProvenanceEnvelope, Score, StatusEvent
from prw.review import (
    LOCAL_OPERATOR,
    DecisionWord,
    ReviewEdge,
    ReviewFragment,
    ReviewSession,
    ValidationDecision,
)
from prw.scale import CalibrationObservation, CalibrationTransform
from prw.schema import StoreError
from prw.sheet_split import SheetSplit
from prw.store import ProjectStore

_DECISION = re.compile(r"\A([1-9][0-9]*)=(accept|reject|defer)\Z")


def session_from_rank(
    pool: Sequence[FragmentChords],
    *,
    joins: tuple[JoinHypothesis, ...],
    transforms: tuple[RigidTransform, ...],
    run: AlgorithmRun,
    proposed: tuple[StatusEvent, ...],
) -> ReviewSession:
    """Build the in-memory session the rank already computed.

    Decisions recorded on this session use ``ReviewSession.decide``. The
    join objects stay the ones ``propose`` returned.
    """
    fragments: list[ReviewFragment] = []
    edges: list[ReviewEdge] = []
    frames: list[CoordinateFrame] = []
    for item in pool:
        if item.outline is None:
            raise ValueError("A stored rank cites each fragment outline.")
        producer: Literal["machine", "human"] = "machine"
        if item.records is not None:
            ranked_producer = item.records.ranked_outline.producer
            if ranked_producer == "human":
                producer = "human"
            elif ranked_producer != "machine":
                raise ValueError("An outline producer is machine or human.")
        fragments.append(
            ReviewFragment(
                label=item.fragment.label,
                fragment_id=item.fragment.id,
                polygon=item.outline,
                epistemic_class="interpretation",
                producer=producer,
            )
        )
        for edge in item.edges:
            edges.append(
                ReviewEdge(
                    edge_id=edge.id,
                    fragment_id=item.fragment.id,
                    geometry=edge.geometry,
                    epistemic_class=edge.epistemic_class,
                )
            )
        frames.append(item.frame)
    return ReviewSession(
        fragments=tuple(fragments),
        edges=tuple(edges),
        joins=joins,
        transforms=transforms,
        frames=tuple(frames),
        run=run,
        proposed=proposed,
        materials=tuple(pool),
    )


def apply_rank_decisions(
    session: ReviewSession,
    specs: Sequence[str],
    *,
    actor: str = LOCAL_OPERATOR,
    decided_at: str,
) -> None:
    """Append ``RANK=accept|reject|defer`` in the full physical order.

    Rank 1 is the first row of that order. It is a hypothesis.
    """
    if not isinstance(specs, Sequence) or isinstance(specs, str | bytes):
        raise TypeError("Decisions are RANK=accept, RANK=reject, or RANK=defer.")
    rows = session.rows()
    for spec in specs:
        if not isinstance(spec, str):
            raise TypeError("A decision is RANK=accept, RANK=reject, or RANK=defer.")
        matched = _DECISION.fullmatch(spec)
        if matched is None:
            raise ValueError("A decision is RANK=accept, RANK=reject, or RANK=defer.")
        position = int(matched.group(1))
        if position > len(rows):
            raise ValueError("A decision rank is a position in the physical order.")
        decision = _decision_word(matched.group(2))
        session.decide(
            rows[position - 1].join_id,
            decision,
            actor=actor,
            decided_at=decided_at,
        )


def write_review_session(
    store: ProjectStore,
    session: ReviewSession,
    sources: Sequence[Path],
) -> None:
    """Insert the session's rows. The same content-derived row stays put.

    Each cited source is read from ``sources``, its SHA-256 is checked
    against the recorded hash, and the bytes are stored with
    ``store_original``. A checksum mismatch raises ``StoreError``.
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("A rank is written into a ProjectStore.")
    if not isinstance(session, ReviewSession):
        raise TypeError("A stored rank is a ReviewSession.")
    if isinstance(sources, str | bytes) or not isinstance(sources, Sequence):
        raise TypeError("Cited sources are paths.")
    _store_cited_originals(store, session, sources)
    for item in session.materials:
        _insert_material(store, item)
    _insert_run(store, session.algorithm_run())
    for frame in session.frames():
        _insert_frame(store, frame)
    for transform in session.transforms():
        _insert_pose(store, transform)
    for join in session.joins():
        _insert_join(store, join)
    for event in session.status_events():
        _insert_status(store, event)
    for decision in session.decisions():
        _insert_decision(store, decision)


def write_source_images(
    store: ProjectStore,
    session: ReviewSession,
    sources: Sequence[tuple[Path, str]],
) -> None:
    """Insert one ``source_image`` row per imported image.

    The media type comes from ingest. TIFF dimensions and color space
    come from the file header; PNG and JPEG dimensions come from
    ``prw.pillow_raster`` and the color space is the decoded Pillow mode
    label documented in the module docstring. ``face`` and
    ``protocol_version`` stay ``unknown`` and ``group_scan`` stays false
    unless the operator states otherwise; this path states neither. Source
    URL and licence stay in the operator sidecar; no columns are added.
    Rerunning does not fail on or duplicate an existing row: the store
    keeps the first row when the content-derived id is already stored.
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("Source images are written into a ProjectStore.")
    if not isinstance(session, ReviewSession):
        raise TypeError("A stored rank is a ReviewSession.")
    by_label = {item.fragment.label: item.fragment for item in session.materials}
    for raw_path, label in sources:
        path = Path(raw_path)
        data = _read_cited_source(path)
        content_hash = hash_value(data)
        media_type, width, height, color_space = _source_row_header(path, data)
        fragment = by_label.get(label)
        if fragment is None:
            raise StoreError(f"No stored fragment has label {label}.")
        store.store_original(data)
        digest = content_hash.removeprefix("sha256:")
        store.insert(
            "source_image",
            {
                "id": content_hash_id(content_hash),
                "content_hash": content_hash,
                "byte_length": len(data),
                "media_type": media_type,
                "pixel_width": width,
                "pixel_height": height,
                "fragment_id": fragment.id,
                "face": "unknown",
                "group_scan": False,
                "color_space": color_space,
                "protocol_version": "unknown",
                "storage_path": f"originals/{digest}",
            },
        )


def _source_row_header(path: Path, data: bytes) -> tuple[str, int, int, str]:
    """Return media type, width, height, and color space for a source row.

    TIFF keeps the ``read_tiff_header`` path unchanged. PNG and JPEG are
    decoded by ``prw.pillow_raster`` for the dimensions, and the color
    space label comes from the same checked header. Any refusal raises
    ``StoreError``, mirroring the existing TIFF handling.
    """
    media_type = sniff_media_type(data)
    if media_type is None:
        raise StoreError(f"{path} has no supported media type for a source row.")
    if media_type == "image/tiff":
        header = read_tiff_header(data)
        if isinstance(header, TiffDecodeFailure):
            raise StoreError(f"{path} does not decode for a source row: {header.kind}.")
        return media_type, header.width, header.height, header.color_space
    raster = read_pillow_raster(data, media_type)
    if isinstance(raster, RasterDecodeFailure):
        raise StoreError(f"{path} does not decode for a source row: {raster.kind}.")
    pillow_header = read_pillow_header(data, media_type)
    if isinstance(pillow_header, RasterDecodeFailure):
        raise StoreError(
            f"{path} does not decode for a source row: {pillow_header.kind}."
        )
    return media_type, raster.width, raster.height, pillow_header.color_space


def write_sheet_split(
    store: ProjectStore,
    split: SheetSplit,
    source_path: Path,
) -> None:
    """Insert one split sheet and its source row into an open project.

    The source bytes are read from ``source_path``, checked against the
    split's content hash, and stored under ``originals/``. One
    ``source_image`` row is written, with ``group_scan`` true when the
    split kept more than one fragment, as [DATA_MODEL.md](../DATA_MODEL.md)
    defines the field. Schema version 4 has no capture-to-fragments link
    and ``fragment_id`` is a required column, so the row cites the first
    kept fragment in scan order. That citation is a documented
    placeholder, not a claim that the capture belongs to that fragment
    alone; Q-PRD-04 stays open. The run, envelope, frame, fragments,
    outlines, and proposed status events are inserted with the same
    helpers a rank uses, so a repeated write of the same content-derived
    row keeps the first row.
    """
    if not isinstance(store, ProjectStore):
        raise TypeError("A split is written into a ProjectStore.")
    if not isinstance(split, SheetSplit):
        raise TypeError("A stored split is a SheetSplit.")
    first = split.fragments[0]
    if str(first.fragment.project_id) != store.project_id:
        raise StoreError("The split fragments belong to a different project.")
    data = _read_cited_source(source_path)
    presented = hash_value(data)
    if presented != split.content_hash:
        raise StoreError(
            f"{source_path} does not match the split source hash. "
            f"Presented {presented}."
        )
    store.store_original(data)
    media_type, width, height, color_space = _source_row_header(source_path, data)
    digest = split.content_hash.removeprefix("sha256:")
    store.insert(
        "source_image",
        {
            "id": content_hash_id(split.content_hash),
            "content_hash": split.content_hash,
            "byte_length": len(data),
            "media_type": media_type,
            "pixel_width": width,
            "pixel_height": height,
            "fragment_id": first.fragment.id,
            "face": "unknown",
            "group_scan": len(split.fragments) > 1,
            "color_space": color_space,
            "protocol_version": "unknown",
            "storage_path": f"originals/{digest}",
        },
    )
    _insert_run(store, split.run)
    _insert_frame(store, split.frame)
    for item in split.fragments:
        _insert_fragment(store, item.fragment)
        _insert_outline(store, item.outline)
        _insert_status(store, item.proposed)


def read_join_ids(store: ProjectStore) -> tuple[uuid.UUID, ...]:
    """Return stored join ids in insertion order."""
    return tuple(uuid.UUID(item) for item in _ids(store, "join_hypothesis"))


def read_decisions(store: ProjectStore) -> tuple[ValidationDecision, ...]:
    """Return stored validation decisions in insertion order."""
    records: list[ValidationDecision] = []
    for row_id in _ids(store, "validation_decision"):
        row = store.fetch("validation_decision", row_id)
        if row is None:
            raise ValueError("A listed validation decision is missing.")
        comment = row.get("comment")
        records.append(
            ValidationDecision(
                id=uuid.UUID(str(row["id"])),
                target_hypothesis_id=uuid.UUID(str(row["target_hypothesis_id"])),
                actor=str(row["actor"]),
                decided_at=str(row["decided_at"]),
                decision=_decision_word(str(row["decision"])),
                comment=None if comment is None else str(comment),
            )
        )
    return tuple(records)


def _cited_hashes(session: ReviewSession) -> frozenset[str]:
    hashes: set[str] = set(session.algorithm_run().provenance.source_hashes)
    for item in session.materials:
        hashes.update(item.envelope.source_hashes)
        records = item.records
        if records is None:
            continue
        hashes.update(records.edge_run.provenance.source_hashes)
        if records.source_run is not None:
            hashes.update(records.source_run.provenance.source_hashes)
        if records.scale_run is not None:
            hashes.update(records.scale_run.provenance.source_hashes)
    hashes.discard("absent")
    return frozenset(hashes)


def _read_cited_source(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        raise StoreError(f"{path} is not a cited source.") from exc
    if len(data) > MAX_INPUT_BYTES:
        raise StoreError(
            f"The image path exceeds the {MAX_INPUT_BYTES}-byte input cap."
        )
    return data


def _store_cited_originals(
    store: ProjectStore,
    session: ReviewSession,
    sources: Sequence[Path],
) -> None:
    cited = _cited_hashes(session)
    if not cited:
        raise StoreError("A stored rank cites at least one source hash.")
    seen: set[str] = set()
    for raw in sources:
        path = Path(raw)
        data = _read_cited_source(path)
        presented = hash_value(data)
        if presented not in cited:
            raise StoreError(
                f"{path} does not match a recorded source hash. Presented {presented}."
            )
        store.store_original(data)
        seen.add(presented)
    missing = cited - seen
    if missing:
        listed = ", ".join(sorted(missing))
        raise StoreError(f"A cited source was not read: {listed}.")


def _decision_word(value: str) -> DecisionWord:
    if value == "accept":
        return "accept"
    if value == "reject":
        return "reject"
    if value == "defer":
        return "defer"
    raise ValueError("A validation decision is accept, reject, or defer.")


def _ids(store: ProjectStore, table: str) -> tuple[str, ...]:
    if table not in {"join_hypothesis", "validation_decision"}:
        raise ValueError("That table is not read back from a rank.")
    rows = store.connection.execute(
        f'SELECT "id" FROM "{table}" ORDER BY rowid'
    ).fetchall()
    return tuple(str(row[0]) for row in rows)


def _insert_material(store: ProjectStore, item: FragmentChords) -> None:
    records = item.records
    if records is not None and records.source_run is not None:
        _insert_run(store, records.source_run)
    if records is not None and records.scale_run is not None:
        _insert_run(store, records.scale_run)
    if records is not None:
        _insert_run(store, records.edge_run)
    else:
        _insert_envelope(store, item.envelope)
    _insert_fragment(store, item.fragment)
    if records is not None and records.source_frame is not None:
        _insert_frame(store, records.source_frame)
    _insert_frame(store, item.frame)
    if records is not None and records.source_outline is not None:
        _insert_outline(store, records.source_outline)
        if records.source_outline_status is not None:
            _insert_status(store, records.source_outline_status)
    if records is not None:
        _insert_outline(store, records.ranked_outline)
        _insert_status(store, records.ranked_outline_status)
        for edge in item.edges:
            _insert_edge(store, edge)
        for event in records.edge_status:
            _insert_status(store, event)
    if item.transform is not None:
        _insert_calibration_transform(store, item.transform)
    if item.observation is not None:
        _insert_observation(store, item.observation)


def _insert_run(store: ProjectStore, run: AlgorithmRun) -> None:
    """Keep the first row when this run id is already stored.

    A scale run and the chord run that reuses its envelope share one
    content id. A later rank of the same inputs does too. ``started_at``
    stays the first value.
    """
    _insert_envelope(store, run.provenance)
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


def _insert_envelope(store: ProjectStore, envelope: ProvenanceEnvelope) -> None:
    store.insert(
        "provenance_envelope",
        _with_id(envelope.id, envelope.content_mapping()),
    )


def _insert_fragment(store: ProjectStore, fragment: Fragment) -> None:
    store.insert(
        "fragment",
        {
            "id": fragment.id,
            "project_id": fragment.project_id,
            "label": fragment.label,
            "identification_status": fragment.identification_status,
        },
    )


def _insert_frame(store: ProjectStore, frame: CoordinateFrame) -> None:
    store.insert("coordinate_frame", _with_id(frame.id, frame.content_mapping()))


def _insert_outline(store: ProjectStore, outline: FragmentOutlineRevision) -> None:
    row: dict[str, object] = {
        "id": outline.id,
        "fragment_id": outline.fragment_id,
        "frame_id": outline.frame_id,
        "polygon": outline.polygon,
        "producer": outline.producer,
        "epistemic_class": outline.epistemic_class,
    }
    if outline.run_id is not None:
        row["run_id"] = outline.run_id
    if outline.operator_id is not None:
        row["operator_id"] = outline.operator_id
    if outline.session_id is not None:
        row["session_id"] = outline.session_id
    if outline.provenance_id is not None:
        row["provenance_id"] = outline.provenance_id
    if outline.supersedes_id is not None:
        row["supersedes_id"] = outline.supersedes_id
    store.insert("fragment_outline_revision", row)


def _insert_edge(store: ProjectStore, edge: EdgeArc) -> None:
    store.insert(
        "edge_arc",
        {
            "id": edge.id,
            "outline_revision_id": edge.outline_revision_id,
            "frame_id": edge.frame_id,
            "geometry": edge.geometry,
            "producer": edge.producer,
            "run_id": edge.run_id,
            "epistemic_class": edge.epistemic_class,
            "provenance_id": edge.provenance_id,
        },
    )


def _insert_observation(
    store: ProjectStore, observation: CalibrationObservation
) -> None:
    store.insert(
        "calibration_observation",
        _with_id(observation.id, observation.content_mapping()),
    )


def _insert_calibration_transform(
    store: ProjectStore, transform: CalibrationTransform
) -> None:
    store.insert(
        "calibration_transform",
        _with_id(transform.id, transform.content_mapping()),
    )


def _insert_pose(store: ProjectStore, transform: RigidTransform) -> None:
    store.insert(
        "rigid_transform",
        _with_id(transform.id, transform.content_mapping()),
    )


def _insert_join(store: ProjectStore, join: JoinHypothesis) -> None:
    store.insert(
        "join_hypothesis",
        {
            "id": join.id,
            "run_id": join.run_id,
            "fragment_a_id": join.fragment_a_id,
            "edge_a_id": join.edge_a_id,
            "fragment_b_id": join.fragment_b_id,
            "edge_b_id": join.edge_b_id,
            "transform_id": join.transform_id,
            "producer": join.producer,
            "scores": [_score_payload(item) for item in join.scores],
            "provenance_id": join.provenance_id,
        },
    )


def _insert_status(store: ProjectStore, event: StatusEvent) -> None:
    store.insert(
        "status_event",
        {
            "id": event.id,
            "target_id": event.target_id,
            "status": event.status,
            "recorded_at": event.recorded_at,
            "actor": event.actor,
        },
    )


def _insert_decision(store: ProjectStore, decision: ValidationDecision) -> None:
    row: dict[str, object] = {
        "id": decision.id,
        "target_hypothesis_id": decision.target_hypothesis_id,
        "actor": decision.actor,
        "decided_at": decision.decided_at,
        "decision": decision.decision,
    }
    if decision.comment is not None:
        row["comment"] = decision.comment
    store.insert("validation_decision", row)


def _score_payload(score: Score) -> dict[str, object]:
    return {
        "value": score.value,
        "run_id": score.run_id,
        "channel": score.channel,
        "hypothesis_type": score.hypothesis_type,
    }


def _with_id(row_id: uuid.UUID, fields: Mapping[str, object]) -> dict[str, object]:
    return {"id": row_id, **fields}
