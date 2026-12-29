"""Build corner-split edge arcs from one outline.

Stage 4 in ``docs/ALGORITHM.md`` builds ``EdgeArc`` rows. This module
implements ``edge_arc`` version ``1``, a new edge version alongside
``edge_chord`` version ``1``. Where ``edge_chord`` emits one chord per
polygon side, ``edge_arc`` splits the outline ring at sharp corners and
emits each resulting chain as a polyline arc. The arc geometry preserves
the observed contour vertices between corners, so a tear curve is matched
as a curve rather than as a straight segment.

A vertex is a split point when the interior angle there is below
``corner_angle_threshold_degrees``. The interior angle is computed from
the observed vertices only; no vertices are invented. Arcs shorter than
the caller's minimum length are omitted, as are zero-length arcs. An
outline with no usable arc is a completed run with no edges.

Frame and minimum-length rules match ``edge_chord`` version 1: a
``fragment_local_mm`` outline records ``minimum_edge_length_mm``; a
``source_pixels`` outline records ``length_unit`` ``px`` and
``minimum_edge_length_px``. Passing a millimetre minimum with any other
frame is a failed run under its own id, including ``attempt_id``, and
emits no edge. The outline object is not modified. This use case emits no
join.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from prw.edge_chord import (
    FailedEdgeChord,
    _minimum,
    _one_minimum,
    _require_machine_outline,
    _require_text,
)
from prw.frames import CoordinateFrame
from prw.identity import content_id
from prw.joins import EdgeArc
from prw.joins import EdgeArcLog as _EdgeArcStore
from prw.outlines import FragmentOutlineRevision
from prw.provenance import (
    AlgorithmRun,
    ProvenanceEnvelope,
    StatusEvent,
    StatusStream,
    run_id_inputs,
)

ALGORITHM_NAME = "edge_arc"
ALGORITHM_VERSION = "1"
DESCRIPTOR = "corner_split_arc"
DEFAULT_CORNER_ANGLE_THRESHOLD_DEGREES = 135.0
CONTOUR_VERTEX_BUDGET = 48

type Point = tuple[float, float]


def _turn_angle_degrees(prev: Point, curr: Point, nxt: Point) -> float:
    """Return the direction change at ``curr`` in degrees, in [0, 180].

    Zero means the two edges are collinear (straight). 180 means a full
    reversal. The interior angle is ``180 - turn`` for a convex vertex.
    """
    in_x = curr[0] - prev[0]
    in_y = curr[1] - prev[1]
    out_x = nxt[0] - curr[0]
    out_y = nxt[1] - curr[1]
    in_len = math.hypot(in_x, in_y)
    out_len = math.hypot(out_x, out_y)
    if in_len == 0.0 or out_len == 0.0:
        return 0.0
    dot = (in_x * out_x + in_y * out_y) / (in_len * out_len)
    dot = max(-1.0, min(1.0, dot))
    return math.degrees(math.acos(dot))


def _split_ring_at_corners(
    polygon: Sequence[Point], corner_threshold_degrees: float
) -> list[tuple[Point, ...]]:
    """Split the closed ring into arcs at sharp corners.

    A vertex whose turn angle exceeds ``180 - corner_threshold_degrees``
    is a split point. Each arc runs from one split point to the next,
    inclusive of both endpoints, following the ring order. Only observed
    vertices are used.
    """
    points = tuple(polygon)
    count = len(points)
    if count < 3:
        return []
    if count >= 2 and points[0] == points[-1]:
        points = points[:-1]
        count = len(points)
    if count < 3:
        return []
    turn_limit = 180.0 - corner_threshold_degrees
    split_indices = [
        index
        for index in range(count)
        if _turn_angle_degrees(
            points[(index - 1) % count], points[index], points[(index + 1) % count]
        )
        > turn_limit
    ]
    if not split_indices:
        # No sharp corners: the whole ring is one arc.
        return [(*points, points[0])]
    arcs: list[tuple[Point, ...]] = []
    for pos, start_index in enumerate(split_indices):
        end_index = split_indices[(pos + 1) % len(split_indices)]
        arc: list[Point] = [points[start_index]]
        current = start_index
        while current != end_index:
            current = (current + 1) % count
            arc.append(points[current])
        arcs.append(tuple(arc))
    return arcs


def _arc_length(arc: Sequence[Point]) -> float:
    return sum(
        math.hypot(
            arc[index][0] - arc[index - 1][0],
            arc[index][1] - arc[index - 1][1],
        )
        for index in range(1, len(arc))
    )


def _arcs(
    polygon: Sequence[Point], minimum: float, corner_threshold: float
) -> tuple[tuple[Point, ...], ...]:
    kept: list[tuple[Point, ...]] = []
    for arc in _split_ring_at_corners(polygon, corner_threshold):
        length = _arc_length(arc)
        if length == 0.0 or length < minimum:
            continue
        kept.append(arc)
    return tuple(kept)


def _parameters(
    *,
    pixel: bool,
    minimum: float,
    corner_threshold: float,
) -> dict[str, object]:
    if pixel:
        return {
            "descriptor": DESCRIPTOR,
            "length_unit": "px",
            "minimum_edge_length_px": minimum,
            "corner_angle_threshold_degrees": corner_threshold,
        }
    return {
        "descriptor": DESCRIPTOR,
        "minimum_edge_length_mm": minimum,
        "corner_angle_threshold_degrees": corner_threshold,
    }


@dataclass(frozen=True, slots=True)
class ArcEdges:
    """One completed ``edge_arc`` run and the edges it inserted."""

    run: AlgorithmRun
    outline: FragmentOutlineRevision
    frame: CoordinateFrame
    edges: tuple[EdgeArc, ...]
    proposed: tuple[StatusEvent, ...]

    def __post_init__(self) -> None:
        if self.run.status != "completed" or self.run.attempt_id is not None:
            raise ValueError("A completed edge run has no attempt_id.")
        if self.frame.kind not in {"fragment_local_mm", "source_pixels"}:
            raise ValueError(
                "A completed edge run is in fragment_local_mm or source_pixels."
            )
        if self.outline.frame_id != self.frame.id:
            raise ValueError("The outline cites the edge frame.")
        if len(self.proposed) != len(self.edges):
            raise ValueError("Each edge is inserted with proposed.")
        for edge, proposed in zip(self.edges, self.proposed, strict=True):
            if (
                edge.run_id != self.run.id
                or edge.provenance_id != self.run.provenance.id
            ):
                raise ValueError("The edge run_id is the completed run.")
            if edge.outline_revision_id != self.outline.id:
                raise ValueError("The edge is scoped to this outline revision.")
            if edge.frame_id != self.frame.id:
                raise ValueError("The edge frame is the outline frame.")
            if edge.epistemic_class != "interpretation" or edge.producer != "machine":
                raise ValueError("An arc edge is a machine interpretation.")
            if proposed.status != "proposed" or proposed.target_id != edge.id:
                raise ValueError("Insert appends proposed on the edge.")
        if (
            self.run.join_ids
            or self.run.assembly_ids
            or self.run.reading_ids
            or self.run.line_ids
            or self.run.line_order_ids
        ):
            raise ValueError("An edge run emits no join.")


class EdgeArcLog:
    """In-memory corner-split arc runs."""

    def __init__(self) -> None:
        self._runs: list[AlgorithmRun] = []
        self._completed: dict[uuid.UUID, ArcEdges] = {}
        self._edges = _EdgeArcStore()
        self._status = StatusStream()

    @property
    def runs(self) -> tuple[AlgorithmRun, ...]:
        return tuple(self._runs)

    @property
    def edges(self) -> tuple[EdgeArc, ...]:
        return self._edges.rows

    def build(
        self,
        outline: FragmentOutlineRevision,
        frame: CoordinateFrame,
        envelope: ProvenanceEnvelope,
        *,
        minimum_edge_length_mm: object | None = None,
        minimum_edge_length_px: object | None = None,
        corner_angle_threshold_degrees: float = DEFAULT_CORNER_ANGLE_THRESHOLD_DEGREES,
        code_version: str,
        recorded_at: str,
    ) -> ArcEdges | FailedEdgeChord:
        """Trace ``outline`` into corner-split arc edges, or record a failed run.

        Exactly one minimum is set. ``minimum_edge_length_mm`` traces a
        ``fragment_local_mm`` outline. ``minimum_edge_length_px`` traces a
        ``source_pixels`` outline and does not write a calibration. A frame
        that does not match that minimum fails the run and emits no edge.
        """
        stored_outline, stored_envelope = _require_machine_outline(outline, envelope)
        if not isinstance(frame, CoordinateFrame):
            raise TypeError("The outline frame is a CoordinateFrame.")
        pixel = _one_minimum(minimum_edge_length_mm, minimum_edge_length_px)
        if pixel:
            minimum = _minimum(minimum_edge_length_px, "minimum_edge_length_px")
            expected = "source_pixels"
        else:
            minimum = _minimum(minimum_edge_length_mm, "minimum_edge_length_mm")
            expected = "fragment_local_mm"
        threshold = float(corner_angle_threshold_degrees)
        if not math.isfinite(threshold) or threshold <= 0.0 or threshold >= 180.0:
            raise ValueError("corner_angle_threshold_degrees is in (0, 180).")
        edge_envelope = ProvenanceEnvelope.create(
            source_hashes=stored_envelope.source_hashes,
            parameters=_parameters(
                pixel=pixel, minimum=minimum, corner_threshold=threshold
            ),
            algorithm_name=ALGORITHM_NAME,
            algorithm_version=ALGORITHM_VERSION,
            code_version=_require_text(code_version, "code_version"),
            decoder_name=stored_envelope.decoder_name,
            decoder_version=stored_envelope.decoder_version,
        )
        completed_id = content_id(run_id_inputs(edge_envelope, "completed", None))
        stored = self._completed.get(completed_id)
        if stored is not None:
            return stored
        if frame.kind != expected:
            run = AlgorithmRun.create(
                edge_envelope, status="failed", started_at=recorded_at
            )
            self._runs.append(run)
            return FailedEdgeChord(run=run, outline=stored_outline)
        if stored_outline.frame_id != frame.id:
            raise ValueError("The outline cites the edge frame.")
        return self._succeed(
            edge_envelope,
            stored_outline,
            frame,
            _arcs(stored_outline.polygon, minimum, threshold),
            recorded_at,
        )

    def _succeed(
        self,
        envelope: ProvenanceEnvelope,
        outline: FragmentOutlineRevision,
        frame: CoordinateFrame,
        arcs: tuple[tuple[Point, ...], ...],
        recorded_at: str,
    ) -> ArcEdges:
        run = AlgorithmRun.create(envelope, status="completed", started_at=recorded_at)
        edges: list[EdgeArc] = []
        proposed: list[StatusEvent] = []
        for geometry in arcs:
            edge = EdgeArc.create(
                outline_revision_id=outline.id,
                frame=frame,
                geometry=geometry,
                run_id=run.id,
                provenance_id=envelope.id,
            )
            event = self._edges.insert(
                self._status,
                edge,
                recorded_at=recorded_at,
                actor=str(run.id),
            )
            edges.append(edge)
            proposed.append(event)
        result = ArcEdges(
            run=run,
            outline=outline,
            frame=frame,
            edges=tuple(edges),
            proposed=tuple(proposed),
        )
        self._runs.append(run)
        self._completed[run.id] = result
        return result
