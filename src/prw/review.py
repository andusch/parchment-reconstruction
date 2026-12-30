"""In-memory review of ranked pairwise joins.

The rank order is ``physical_join_order``. This module does not score joins
and does not read ``benchmarks/``. A join stays epistemic class ``hypothesis``.
A validation decision is appended. It does not rewrite the join and it does
not drop another join from the list. The session is not a project directory.
A project is optional. This module does not open one. The project format
is ADR-0007 option 3.

The actor string ``local-operator`` is one local operator. ``Q-PRD-01`` stays
open, and the session does not store a person's name.

A rank without a caller-supplied scale stays in ``source_pixels``. The frame
records ``length_unit`` ``px``, calibration stays absent, and no millimetre
scale is invented.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal, overload

from prw.edge_chord import EdgeChordLog, FailedEdgeChord
from prw.frames import CoordinateFrame
from prw.ingest import MAX_INPUT_BYTES, IntegrityFailure, UnsupportedMediaType
from prw.join_rank import HUMAN_REVIEW_COUNT, physical_join_order, require_review_count
from prw.joins import JoinHypothesis, RigidTransform
from prw.lossless_tiff import TiffDecodeFailure
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.pairwise_join import (
    ChordRecords,
    FailedPairwiseJoin,
    FragmentChords,
    PairwiseJoinLog,
)
from prw.pillow_raster import RasterDecodeFailure
from prw.provenance import (
    AlgorithmRun,
    HypothesisStatus,
    ProvenanceEnvelope,
    StatusEvent,
    StatusStream,
)
from prw.scale import (
    CalibrationObservation,
    CalibrationTransform,
    CallerScale,
    ScaledOutline,
    ScaleLog,
    UnscaledOutline,
)
from prw.segment import (
    FRAME_MODE_SUPPORT,
    NOT_ABOVE_FRAME_SPLIT,
    FailedSegmentation,
    SegmentationLog,
    SegmentedOutline,
    pool_project_id,
)

type Point = tuple[float, float]
type DecisionWord = Literal["accept", "reject", "defer"]

LOCAL_OPERATOR = "local-operator"
REVIEW_BANNER = (
    "These joins are hypotheses. Each row is a hypothesis. Rank 1 is the "
    "first row of the physical score sort. It is not a historical join and "
    "it is not the answer."
)
PLACEMENT_CAPTION = (
    "Placement sketch of this hypothesis in fragment-local millimetres. "
    "The moved outline follows the stored pose. This is not a page and not "
    "a historical join."
)
PLACEMENT_CAPTION_PX = (
    "Placement sketch of this hypothesis in the anchor fragment's source "
    "pixels. Calibration is absent and no millimetre scale is invented. "
    "The moved outline follows the stored pose. This is not a page and not "
    "a historical join."
)
DECISION_NOTE = (
    "A validation decision does not delete other hypotheses and does not "
    "change epistemic class."
)
EMPTY_JOINS = "No join hypothesis was proposed."


@dataclass(frozen=True, slots=True)
class PoolImage:
    """One labeled image path. The label is not a reconstruction."""

    label: str
    path: Path

    def __post_init__(self) -> None:
        if self.label == "":
            raise ValueError("A fragment label is required.")
        object.__setattr__(self, "path", Path(self.path))


@dataclass(frozen=True, slots=True)
class RankRequest:
    """Inputs for one rank, matching the headless pool flags.

    ``pixels_per_mm`` and ``uncertainty`` are supplied together or both
    absent. Both absent ranks in ``source_pixels`` with calibration absent;
    no millimetre scale is invented. A millimetre minimum edge length applies
    only when a scale is measured. ``border_mount_treatment`` is omitted,
    ``not_above_frame_split``, or ``frame_mode_support``. Omitted leaves
    the threshold mask unchanged, the same default as ``prw rank``.
    """

    images: tuple[PoolImage, ...]
    foreground_threshold: int
    pixels_per_mm: float | None
    uncertainty: float | None
    minimum_edge_length_mm: float
    code_version: str
    recorded_at: str
    border_mount_treatment: str | None = None

    def __post_init__(self) -> None:
        if (self.pixels_per_mm is None) != (self.uncertainty is None):
            raise ValueError(
                "pixels_per_mm and uncertainty are supplied together or both absent."
            )
        if self.pixels_per_mm is None and self.minimum_edge_length_mm != 0.0:
            raise ValueError(
                "minimum_edge_length_mm applies only when pixels_per_mm is measured."
            )
        if self.border_mount_treatment not in (
            None,
            NOT_ABOVE_FRAME_SPLIT,
            FRAME_MODE_SUPPORT,
        ):
            raise ValueError(
                "border_mount_treatment is not_above_frame_split or "
                "frame_mode_support, or omitted."
            )


@dataclass(frozen=True, slots=True)
class ReviewFailure:
    """A pipeline failure. It is not a join and it has no epistemic class."""

    record: str
    detail: str


@dataclass(frozen=True, slots=True)
class ReviewFragment:
    """One outline shown beside the joins, in the rank's frame.

    The polygon is in ``fragment_local_mm`` for a calibrated rank and in
    ``source_pixels`` when calibration is absent. A pixel polygon is not a
    millimetre measurement. Producer is ``machine`` for a detector outline
    and ``human`` for an operator-supplied outline (ADR 0013, ADR 0025).
    """

    label: str
    fragment_id: uuid.UUID
    polygon: tuple[Point, ...]
    epistemic_class: Literal["interpretation"]
    producer: Literal["machine", "human"]


@dataclass(frozen=True, slots=True)
class ReviewEdge:
    """One chord in the rank's frame. The class is ``interpretation``.

    The geometry is in ``fragment_local_mm`` for a calibrated rank and in
    ``source_pixels`` when calibration is absent.
    """

    edge_id: uuid.UUID
    fragment_id: uuid.UUID
    geometry: tuple[Point, ...]
    epistemic_class: Literal["interpretation"]


@dataclass(frozen=True, slots=True)
class ReviewJoinRow:
    """One ranked hypothesis a reviewer can read."""

    rank: int
    join_id: uuid.UUID
    epistemic_class: Literal["hypothesis"]
    fragment_a_label: str
    fragment_b_label: str
    score: float
    channel: Literal["physical"]
    status: HypothesisStatus
    decision: DecisionWord | None

    def __post_init__(self) -> None:
        if self.rank < 1:
            raise ValueError("Rank is a position starting at 1.")
        if self.epistemic_class != "hypothesis":
            raise ValueError("A join's epistemic class is hypothesis.")
        if self.channel != "physical":
            raise ValueError("This review sorts the physical channel.")


@dataclass(frozen=True, slots=True)
class PlacementSketch:
    """Two outlines in the anchor fragment's rank frame.

    The pose maps fragment A into fragment B. The frame is
    ``fragment_local_mm`` for a calibrated rank and ``source_pixels`` when
    calibration is absent. The sketch is still a hypothesis.
    """

    caption: str
    frame: Literal["fragment_local_mm", "source_pixels"]
    epistemic_class: Literal["hypothesis"]
    anchor_label: str
    moved_label: str
    anchor_polygon: tuple[Point, ...]
    moved_polygon: tuple[Point, ...]
    anchor_edge: tuple[Point, ...]
    moved_edge: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class ValidationDecision:
    """Append-only decision. The id is a random UUID.

    See ``ValidationDecision`` in ``docs/DATA_MODEL.md``. Accept does not
    re-type the target.
    """

    id: uuid.UUID
    target_hypothesis_id: uuid.UUID
    actor: str
    decided_at: str
    decision: DecisionWord
    comment: str | None = None

    def __post_init__(self) -> None:
        if self.id.version != 4:
            raise ValueError("A validation decision id is a random UUID.")
        if self.decision not in {"accept", "reject", "defer"}:
            raise ValueError("A validation decision is accept, reject, or defer.")
        if self.actor == "":
            raise ValueError("actor is required.")
        _require_utc(self.decided_at)
        if self.comment is not None and self.comment == "":
            raise ValueError("An empty comment is omitted.")


class ReviewSession:
    """Ranked joins plus an append-only decision log.

    Join objects stay as they were inserted. Rank is derived on read.
    """

    def __init__(
        self,
        *,
        fragments: tuple[ReviewFragment, ...],
        edges: tuple[ReviewEdge, ...],
        joins: tuple[JoinHypothesis, ...],
        transforms: tuple[RigidTransform, ...],
        frames: tuple[CoordinateFrame, ...],
        run: AlgorithmRun,
        proposed: tuple[StatusEvent, ...],
        materials: tuple[FragmentChords, ...] = (),
    ) -> None:
        self._fragments = {item.fragment_id: item for item in fragments}
        self._edges = {item.edge_id: item for item in edges}
        self._joins = joins
        self._joins_by_id: dict[uuid.UUID, JoinHypothesis] = {}
        for join in joins:
            self._joins_by_id.setdefault(join.id, join)
        self._transforms = {item.id: item for item in transforms}
        self._frames = {item.id: item for item in frames}
        self._run = run
        self.materials = materials
        self._status = StatusStream()
        for event in proposed:
            self._status.replay(event)
        self._decisions: list[ValidationDecision] = []
        self._row_cache: tuple[ReviewJoinRow, ...] | None = None
        self._rows_by_id: dict[uuid.UUID, ReviewJoinRow] = {}
        self._cache_stamp: tuple[int, int] | None = None
        self._order_cache: tuple[JoinHypothesis, ...] | None = None
        self._order_stamp: int | None = None

    def banner(self) -> str:
        """The sentence shown above every ranked list."""
        return REVIEW_BANNER

    def decision_note(self) -> str:
        """The sentence shown beside the decision buttons."""
        return DECISION_NOTE

    def fragments(self) -> tuple[ReviewFragment, ...]:
        """Loaded outlines, in pool order."""
        return tuple(self._fragments.values())

    def edges(self) -> tuple[ReviewEdge, ...]:
        """Chords in pool order. The class is ``interpretation``."""
        return tuple(self._edges.values())

    def outline_line(self) -> str:
        """One line naming the loaded outlines and their epistemic class."""
        labels = ", ".join(item.label for item in self.fragments())
        if labels == "":
            return "No outline was loaded."
        return f"Loaded outlines, epistemic class interpretation: {labels}."

    def algorithm_run(self) -> AlgorithmRun:
        """The pairwise join run. A decision does not replace it."""
        return self._run

    def joins(self) -> tuple[JoinHypothesis, ...]:
        """Every join stored for this run, including a rejected one."""
        return self._joins

    def transforms(self) -> tuple[RigidTransform, ...]:
        """The pose stored for each join."""
        return tuple(self._transforms.values())

    def frames(self) -> tuple[CoordinateFrame, ...]:
        """Frames cited by those poses."""
        return tuple(self._frames.values())

    def status_events(self) -> tuple[StatusEvent, ...]:
        """Status events in append order, including a later rejection."""
        return self._status.events

    def hypothesis_ids(self) -> tuple[uuid.UUID, ...]:
        """Every join id stored for this run, including a rejected one."""
        return tuple(join.id for join in self._joins)

    def content_bytes(self, join_id: uuid.UUID) -> bytes:
        """Canonical join content. A decision does not change these bytes."""
        return self._require_join(join_id).content_bytes()

    def rows(self) -> tuple[ReviewJoinRow, ...]:
        """Physical order. A rejected join stays. Rank is the position."""
        return self._ranked_rows()

    def row(self, join_id: uuid.UUID) -> ReviewJoinRow:
        """The ranked row for one join.

        Rank is that join's position in the full physical order. A join the
        order omits has no row.
        """
        self._ranked_rows()
        found = self._rows_by_id.get(join_id)
        if found is None:
            raise ValueError("No join hypothesis has that id.")
        return found

    def _ranked_rows(self) -> tuple[ReviewJoinRow, ...]:
        stamp = (len(self._status), len(self._decisions))
        cached = self._row_cache
        if cached is not None and self._cache_stamp == stamp:
            return cached
        ordered = self._ordered_joins()
        decisions = self._decision_by_join()
        built: list[ReviewJoinRow] = []
        by_id: dict[uuid.UUID, ReviewJoinRow] = {}
        for position, join in enumerate(ordered, start=1):
            row = self._make_row(position, join, decisions.get(join.id))
            built.append(row)
            by_id.setdefault(join.id, row)
        stored = tuple(built)
        self._row_cache = stored
        self._rows_by_id = by_id
        self._cache_stamp = stamp
        return stored

    def _ordered_joins(self) -> tuple[JoinHypothesis, ...]:
        count = len(self._status)
        cached = self._order_cache
        if cached is not None and self._order_stamp == count:
            return cached
        ordered = physical_join_order(self._joins, (self._run,), self._status)
        self._order_cache = ordered
        self._order_stamp = count
        return ordered

    def _decision_by_join(self) -> dict[uuid.UUID, DecisionWord]:
        latest: dict[uuid.UUID, DecisionWord] = {}
        for decision in self._decisions:
            latest[decision.target_hypothesis_id] = decision.decision
        return latest

    def _make_row(
        self,
        position: int,
        join: JoinHypothesis,
        decision: DecisionWord | None,
    ) -> ReviewJoinRow:
        status = self._status.current_status(join.id)
        if status is None:
            raise ValueError("A join has a status event.")
        channel = join.scores[0].channel
        if channel != "physical":
            raise ValueError("This review sorts the physical channel.")
        return ReviewJoinRow(
            rank=position,
            join_id=join.id,
            epistemic_class=join.epistemic_class,
            fragment_a_label=self._fragments[join.fragment_a_id].label,
            fragment_b_label=self._fragments[join.fragment_b_id].label,
            score=float(join.scores[0].value),
            channel=channel,
            status=status,
            decision=decision,
        )

    def _clear_row_cache(self) -> None:
        self._row_cache = None
        self._rows_by_id = {}
        self._cache_stamp = None

    def _note_decision(self, join_id: uuid.UUID) -> None:
        """Refresh one cached row after a validation decision.

        Accept, reject, and defer do not change the physical order. Reject
        appends ``rejected-via-ValidationDecision``, and that status stays
        in the order. The cached sequence is kept and that one row is
        replaced. A join the order omits drops the cache.
        """
        cached = self._row_cache
        found = self._rows_by_id.get(join_id)
        if cached is None or found is None:
            self._clear_row_cache()
            return
        index = found.rank - 1
        if index >= len(cached) or cached[index].join_id != join_id:
            self._clear_row_cache()
            return
        join = self._joins_by_id.get(join_id)
        if join is None:
            self._clear_row_cache()
            return
        updated = self._make_row(
            found.rank,
            join,
            self._decision_by_join().get(join_id),
        )
        rows = list(cached)
        rows[index] = updated
        self._row_cache = tuple(rows)
        self._rows_by_id[join_id] = updated
        self._cache_stamp = (len(self._status), len(self._decisions))

    def placement(self, join_id: uuid.UUID) -> PlacementSketch:
        """Draw fragment A into fragment B's rank frame."""
        join = self._require_join(join_id)
        transform = self._transforms[join.transform_id]
        anchor_frame = self._frames[transform.to_frame_id]
        frame_kind = anchor_frame.kind
        if frame_kind == "fragment_local_mm":
            caption = PLACEMENT_CAPTION
        elif frame_kind == "source_pixels":
            caption = PLACEMENT_CAPTION_PX
        else:
            raise ValueError("A join pose uses fragment_local_mm or source_pixels.")
        anchor = self._fragments[join.fragment_b_id]
        moved = self._fragments[join.fragment_a_id]
        return PlacementSketch(
            caption=caption,
            frame=frame_kind,
            epistemic_class="hypothesis",
            anchor_label=anchor.label,
            moved_label=moved.label,
            anchor_polygon=anchor.polygon,
            moved_polygon=tuple(_apply(point, transform) for point in moved.polygon),
            anchor_edge=self._edges[join.edge_b_id].geometry,
            moved_edge=tuple(
                _apply(point, transform)
                for point in self._edges[join.edge_a_id].geometry
            ),
        )

    def decide(
        self,
        join_id: uuid.UUID,
        decision: DecisionWord,
        *,
        actor: str,
        decided_at: str,
        comment: str | None = None,
    ) -> ValidationDecision:
        """Append a decision. Reject also appends a status event.

        The join row is not replaced. Other joins stay in ``hypothesis_ids``.
        Accept and defer do not change status and do not change epistemic class.
        """
        join = self._require_join(join_id)
        if decision not in {"accept", "reject", "defer"}:
            raise ValueError("A validation decision is accept, reject, or defer.")
        stored_comment = None if comment in (None, "") else comment
        record = ValidationDecision(
            id=uuid.uuid4(),
            target_hypothesis_id=join.id,
            actor=actor,
            decided_at=decided_at,
            decision=decision,
            comment=stored_comment,
        )
        if decision == "reject":
            self._status.append(
                target_id=join.id,
                status="rejected-via-ValidationDecision",
                recorded_at=decided_at,
                actor=actor,
            )
        self._decisions.append(record)
        self._note_decision(join.id)
        return record

    def decisions(self) -> tuple[ValidationDecision, ...]:
        """Decisions in append order."""
        return tuple(self._decisions)

    def _require_join(self, join_id: uuid.UUID) -> JoinHypothesis:
        found = self._joins_by_id.get(join_id)
        if found is None:
            raise ValueError("No join hypothesis has that id.")
        return found


def row_line(row: ReviewJoinRow) -> str:
    """One list line. Rank 1 uses the same hypothesis word as every other row."""
    decision = "" if row.decision is None else f"  validation {row.decision}"
    return (
        f"Rank {row.rank} hypothesis  {row.fragment_a_label} + "
        f"{row.fragment_b_label}  physical score {row.score}  "
        f"status {row.status}{decision}"
    )


def hypothesis_lines(session: ReviewSession) -> tuple[str, ...]:
    """Every line of the physical order. Rank is the full-list position."""
    rows = session.rows()
    if not rows:
        return (EMPTY_JOINS,)
    return tuple(row_line(row) for row in rows)


def shown_hypothesis_lines(
    session: ReviewSession,
    n: int = HUMAN_REVIEW_COUNT,
) -> tuple[str, ...]:
    """The top-N lines the review window lists.

    ``rows`` stays the full order. This prefix does not drop a hypothesis
    and does not renumber rank. A census shorter than ``n`` is shown whole.
    """
    shown = session.rows()[: require_review_count(n)]
    if not shown:
        return (EMPTY_JOINS,)
    return tuple(row_line(row) for row in shown)


def review_list_heading(shown: int, total: int) -> str:
    """Name the visible prefix and the census it was cut from."""
    if isinstance(shown, bool) or isinstance(total, bool):
        raise TypeError("A review count is an integer.")
    if not isinstance(shown, int) or not isinstance(total, int):
        raise TypeError("A review count is an integer.")
    if shown < 0 or total < 0 or shown > total:
        raise ValueError("A review list shows a prefix of the hypotheses.")
    return f"Showing {shown} of {total} hypotheses."


def failure_line(failure: ReviewFailure) -> str:
    """One status line for a pipeline failure."""
    return f"{failure.record}: {failure.detail}"


# Bookkeeping for a rank that did not finish. It is not a score and it does
# not replace ``pairwise_rigid_join``. A completed rank does not write it.
WORKER_RANK_ALGORITHM = "worker_rank"
WORKER_RANK_VERSION = "1"


@dataclass(frozen=True, slots=True)
class RankCancelled:
    """A rank that stopped between stages.

    ``run.status`` is ``cancelled``. ``records`` are the evidence rows
    already produced, including that run. They stay. The run is not a
    completed rank, and it is not a mate.
    """

    stage: str
    run: AlgorithmRun
    records: tuple[object, ...]


def stopped_rank_run(
    request: RankRequest,
    *,
    status: Literal["cancelled", "failed"],
    stage: str,
    source_hashes: Sequence[str],
    decoder_name: str,
    decoder_version: str,
    reason: str | None = None,
) -> AlgorithmRun:
    """One non-completed rank attempt. Status is written once.

    ``reason`` is stored in the parameter blob. ``worker_terminated`` is the
    hard-kill reason. A cancelled run omits it. The blob is not a new column.
    """
    if status not in {"cancelled", "failed"}:
        raise ValueError("A stopped rank is cancelled or failed.")
    parameters: dict[str, object] = {
        "code_version": request.code_version,
        "foreground_threshold": request.foreground_threshold,
        "image_labels": [image.label for image in request.images],
        "job": "rank",
        "minimum_edge_length_mm": request.minimum_edge_length_mm,
        "pixels_per_mm": request.pixels_per_mm,
        "stage": stage,
        "uncertainty": request.uncertainty,
    }
    if request.border_mount_treatment is not None:
        parameters["border_mount_treatment"] = request.border_mount_treatment
    if reason is not None:
        if reason == "":
            raise ValueError("A stopped rank reason is omitted or non-empty.")
        parameters["reason"] = reason
    envelope = ProvenanceEnvelope.create(
        source_hashes=tuple(sorted(source_hashes)),
        parameters=parameters,
        algorithm_name=WORKER_RANK_ALGORITHM,
        algorithm_version=WORKER_RANK_VERSION,
        code_version=request.code_version,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
    )
    return AlgorithmRun.create(
        envelope,
        status=status,
        started_at=request.recorded_at,
    )


def _presented_hash(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _stop_rank(
    request: RankRequest,
    stage: str,
    *,
    should_cancel: Callable[[], bool] | None,
    on_stage: Callable[[str], None] | None,
    records: list[object],
    source_hashes: list[str],
    decoder_name: str,
    decoder_version: str,
) -> RankCancelled | None:
    """Announce ``stage``, then stop when a cancel is waiting.

    The announcement happens first so a parent can answer the progress line
    before the next stage reads a source. A caller that passes neither
    callback leaves the success path unchanged.
    """
    if on_stage is not None:
        on_stage(stage)
    if should_cancel is None or not should_cancel():
        return None
    run = stopped_rank_run(
        request,
        status="cancelled",
        stage=stage,
        source_hashes=source_hashes,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
    )
    return RankCancelled(stage=stage, run=run, records=(*records, run))


@overload
def load_ranked_joins(request: RankRequest) -> ReviewSession | ReviewFailure: ...


@overload
def load_ranked_joins(
    request: RankRequest,
    *,
    should_cancel: Callable[[], bool] | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> ReviewSession | ReviewFailure | RankCancelled: ...


def load_ranked_joins(
    request: RankRequest,
    *,
    should_cancel: Callable[[], bool] | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> ReviewSession | ReviewFailure | RankCancelled:
    """Segment, scale, trace, and rank one pool.

    Detected fragments are confirmed before pairing, which is the same
    admission rule the headless rank command uses. Ground-truth label files
    are refused before any join is proposed.

    A supplied scale converts each outline into ``fragment_local_mm``. An
    absent scale keeps every outline in ``source_pixels``: no calibration
    observation is written and no millimetre scale is invented.
    """
    _validate_request(request)
    scale = _caller_scale(request)
    fragments: list[ReviewFragment] = []
    edges: list[ReviewEdge] = []
    chords: list[FragmentChords] = []
    frames: list[CoordinateFrame] = []
    kept: list[object] = []
    source_hashes: list[str] = []
    decoder_name = "unreached"
    decoder_version = "0"
    for image in request.images:
        stopped = _stop_rank(
            request,
            "segment",
            should_cancel=should_cancel,
            on_stage=on_stage,
            records=kept,
            source_hashes=source_hashes,
            decoder_name=decoder_name,
            decoder_version=decoder_version,
        )
        if stopped is not None:
            return stopped
        with image.path.open("rb") as handle:
            presented = handle.read(MAX_INPUT_BYTES + 1)
        if len(presented) > MAX_INPUT_BYTES:
            raise ValueError(
                f"The image path exceeds the {MAX_INPUT_BYTES}-byte input cap."
            )
        source_hashes.append(_presented_hash(presented))
        segmented = SegmentationLog().segment(
            presented,
            project_id=pool_project_id(image.label),
            label=image.label,
            foreground_threshold=request.foreground_threshold,
            code_version=request.code_version,
            recorded_at=request.recorded_at,
            border_mount_treatment=request.border_mount_treatment,
        )
        failure = _segment_failure(segmented)
        if failure is not None:
            return failure
        if not isinstance(segmented, SegmentedOutline):
            raise TypeError("Segmentation returned an unknown record.")
        decoder_name = segmented.run.provenance.decoder_name
        decoder_version = segmented.run.provenance.decoder_version
        kept.extend(
            (
                segmented.fragment,
                segmented.frame,
                segmented.outline,
                segmented.run,
                segmented.proposed,
            )
        )
        stopped = _stop_rank(
            request,
            "scale",
            should_cancel=should_cancel,
            on_stage=on_stage,
            records=kept,
            source_hashes=source_hashes,
            decoder_name=decoder_name,
            decoder_version=decoder_version,
        )
        if stopped is not None:
            return stopped
        placed = ScaleLog().apply(
            segmented.outline,
            segmented.frame,
            scale,
            source_hashes=segmented.run.provenance.source_hashes,
            code_version=segmented.run.provenance.code_version,
            decoder_name=segmented.run.provenance.decoder_name,
            decoder_version=segmented.run.provenance.decoder_version,
            recorded_at=request.recorded_at,
        )
        observation: CalibrationObservation | None
        transform: CalibrationTransform | None
        if isinstance(placed, UnscaledOutline):
            # Pixel space. Calibration is absent and none is invented.
            outline = placed.outline
            frame = segmented.frame
            envelope = segmented.run.provenance
            observation = None
            transform = None
            minimum_edge_px: float | None = 0.0
            minimum_edge_mm: float | None = None
        elif isinstance(placed, ScaledOutline):
            outline = placed.outline
            frame = placed.frame
            envelope = placed.run.provenance
            observation = placed.observation
            transform = placed.transform
            minimum_edge_px = None
            minimum_edge_mm = request.minimum_edge_length_mm
            kept.extend(
                (
                    placed.outline,
                    placed.frame,
                    placed.observation,
                    placed.transform,
                    placed.run,
                    placed.proposed,
                )
            )
        else:
            raise TypeError("Scale returned an unknown record.")
        stopped = _stop_rank(
            request,
            "edge_chord",
            should_cancel=should_cancel,
            on_stage=on_stage,
            records=kept,
            source_hashes=source_hashes,
            decoder_name=decoder_name,
            decoder_version=decoder_version,
        )
        if stopped is not None:
            return stopped
        traced = EdgeChordLog().build_tractable(
            outline,
            frame,
            envelope,
            code_version=request.code_version,
            recorded_at=request.recorded_at,
            minimum_edge_length_px=minimum_edge_px,
            minimum_edge_length_mm=minimum_edge_mm,
        )
        if isinstance(traced, FailedEdgeChord):
            return ReviewFailure("FailedEdgeChord", "no edge")
        kept.extend((traced.run, traced.frame, *traced.edges, *traced.proposed))
        if isinstance(placed, UnscaledOutline):
            records = ChordRecords(
                edge_run=traced.run,
                edge_status=traced.proposed,
                ranked_outline=traced.outline,
                ranked_outline_status=segmented.proposed,
                source_frame=segmented.frame,
                source_outline=segmented.outline,
                source_outline_status=segmented.proposed,
                source_run=segmented.run,
            )
        elif isinstance(placed, ScaledOutline):
            records = ChordRecords(
                edge_run=traced.run,
                edge_status=traced.proposed,
                ranked_outline=traced.outline,
                ranked_outline_status=placed.proposed,
                scale_run=placed.run,
                source_frame=segmented.frame,
                source_outline=segmented.outline,
                source_outline_status=segmented.proposed,
                source_run=segmented.run,
            )
        else:
            raise TypeError("Scale returned an unknown record.")
        fragment = segmented.fragment.confirm()
        fragments.append(_fragment(fragment, outline))
        for edge in traced.edges:
            edges.append(
                ReviewEdge(
                    edge_id=edge.id,
                    fragment_id=fragment.id,
                    geometry=edge.geometry,
                    epistemic_class=edge.epistemic_class,
                )
            )
        frames.append(traced.frame)
        chords.append(
            FragmentChords(
                fragment=fragment,
                frame=traced.frame,
                edges=traced.edges,
                envelope=traced.run.provenance,
                observation=observation,
                transform=transform,
                outline=outline.polygon,
                records=records,
            )
        )
    stopped = _stop_rank(
        request,
        "pairwise_join",
        should_cancel=should_cancel,
        on_stage=on_stage,
        records=kept,
        source_hashes=source_hashes,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
    )
    if stopped is not None:
        return stopped
    proposed = PairwiseJoinLog().propose(
        chords,
        code_version=request.code_version,
        recorded_at=request.recorded_at,
    )
    if isinstance(proposed, FailedPairwiseJoin):
        return ReviewFailure("FailedPairwiseJoin", "no pose")
    return ReviewSession(
        fragments=tuple(fragments),
        edges=tuple(edges),
        joins=proposed.joins,
        transforms=proposed.transforms,
        frames=tuple(frames),
        run=proposed.run,
        proposed=proposed.proposed,
        materials=tuple(chords),
    )


def _caller_scale(request: RankRequest) -> CallerScale | None:
    """The supplied measurement, or ``None`` for an uncalibrated pixel rank."""
    if request.pixels_per_mm is None or request.uncertainty is None:
        return None
    return CallerScale(
        pixels_per_mm=request.pixels_per_mm,
        uncertainty=request.uncertainty,
        producer="human",
    )


def _fragment(fragment: Fragment, outline: FragmentOutlineRevision) -> ReviewFragment:
    if outline.producer != "machine":
        raise ValueError("A segmented outline has producer machine.")
    return ReviewFragment(
        label=fragment.label,
        fragment_id=fragment.id,
        polygon=outline.polygon,
        epistemic_class=outline.epistemic_class,
        producer=outline.producer,
    )


def _validate_request(request: RankRequest) -> None:
    if not isinstance(request, RankRequest):
        raise TypeError("Rank reads a RankRequest.")
    if isinstance(request.images, str | bytes) or not isinstance(request.images, tuple):
        raise TypeError("A pool is a tuple of images.")
    if not request.images:
        raise ValueError("A pool image is one label and one existing path.")
    if request.code_version == "":
        raise ValueError("code_version is required.")
    if isinstance(request.foreground_threshold, bool):
        raise TypeError("foreground_threshold is an integer from 0 through 255.")
    _require_utc(request.recorded_at)
    seen: set[str] = set()
    for image in request.images:
        if not isinstance(image, PoolImage):
            raise TypeError("A pool image is a label and a path.")
        if image.label in seen:
            raise ValueError("A fragment label is given once.")
        seen.add(image.label)
        if not image.path.is_file():
            raise ValueError(f"{image.path} is not a fixture image.")
        _refuse_join_label(image.path)


def _refuse_join_label(path: Path) -> None:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        return
    if _contains_join_label(loaded):
        raise ValueError("A BenchmarkLabel join file is not a rank path.")


def _contains_join_label(value: object) -> bool:
    if isinstance(value, dict):
        return value.get("kind") == "join"
    if isinstance(value, list):
        return any(
            isinstance(item, dict) and item.get("kind") == "join" for item in value
        )
    return False


def _segment_failure(result: object) -> ReviewFailure | None:
    if isinstance(result, SegmentedOutline):
        return None
    if isinstance(result, IntegrityFailure):
        return ReviewFailure(
            "IntegrityFailure",
            f"presented {result.presented_hash} expected {result.expected_hash}",
        )
    if isinstance(result, UnsupportedMediaType):
        return ReviewFailure(
            "UnsupportedMediaType",
            f"byte_length {result.byte_length}",
        )
    if isinstance(result, TiffDecodeFailure):
        return ReviewFailure("TiffDecodeFailure", result.kind)
    if isinstance(result, RasterDecodeFailure):
        return ReviewFailure("RasterDecodeFailure", result.kind)
    if isinstance(result, FailedSegmentation):
        return ReviewFailure("FailedSegmentation", result.kind)
    return None


def _apply(point: Point, transform: RigidTransform) -> Point:
    cosine = math.cos(transform.rotation_radians)
    sine = math.sin(transform.rotation_radians)
    x_coord, y_coord = point
    return (
        cosine * x_coord - sine * y_coord + transform.translation_x,
        sine * x_coord + cosine * y_coord + transform.translation_y,
    )


def _require_utc(value: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError("A timestamp is UTC ISO-8601.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("A timestamp is UTC ISO-8601.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("A timestamp is UTC ISO-8601.")
    return value
