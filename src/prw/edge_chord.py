"""Build chord edge arcs from one outline.

Stage 4 in ``docs/ALGORITHM.md`` builds ``EdgeArc`` rows. The implemented
algorithm is ``edge_chord`` version ``1``. Each polygon side, including the
side that closes the ring, is a chord: the ordered endpoints.

A ``fragment_local_mm`` outline records ``descriptor`` ``chord`` and
``minimum_edge_length_mm``. Passing that millimetre minimum with any other
frame is a failed run under its own id, including ``attempt_id``, and emits
no edge. A ``source_pixels`` outline records ``length_unit`` ``px`` and
``minimum_edge_length_px``. Those lengths are pixels. They are not
millimetres and they do not create a calibration.

``build_tractable`` repeats the trace with ``contour_vertex_budget`` when
the first trace keeps more chords than that budget. The second trace samples
the ring at equal arc length, keeps at most that many original vertices, and
records ``contour_spacing`` in the same frame's unit. The outline object
stays. An outline with no usable side is a completed run with no edges.
This use case emits no join.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from prw.frames import CoordinateFrame
from prw.identity import content_id
from prw.joins import EdgeArc, EdgeArcLog
from prw.outlines import FragmentOutlineRevision
from prw.provenance import (
    AlgorithmRun,
    ProvenanceEnvelope,
    StatusEvent,
    StatusStream,
    run_id_inputs,
)

ALGORITHM_NAME = "edge_chord"
ALGORITHM_VERSION = "1"
DESCRIPTOR = "chord"
# Pairing every side of a multi-thousand-vertex outline does not finish.
# Rank keeps at most this many chords per fragment.
CONTOUR_VERTEX_BUDGET = 48
type Point = tuple[float, float]
type Chord = tuple[Point, Point]


def _require_text(value: str, label: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError(f"{label} is required.")
    return value


def _minimum(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{label} is a finite number.")
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise ValueError(f"{label} is zero or a positive finite number.")
    return number


def _one_minimum(
    minimum_edge_length_mm: object | None,
    minimum_edge_length_px: object | None,
) -> bool:
    """Return whether the trace is in pixels.

    Exactly one of the two minimums is set.
    """
    if (minimum_edge_length_mm is None) == (minimum_edge_length_px is None):
        raise ValueError("A chord run records one minimum length.")
    return minimum_edge_length_px is not None


def _budget(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("contour_vertex_budget is an integer.")
    if value < 3:
        raise ValueError("contour_vertex_budget is at least 3.")
    return value


def _distance(start: Point, end: Point) -> float:
    return math.hypot(end[0] - start[0], end[1] - start[1])


def _closed_cumulative(polygon: Sequence[Point]) -> tuple[tuple[float, ...], float]:
    cumulative = [0.0]
    for index in range(1, len(polygon)):
        step = _distance(polygon[index - 1], polygon[index])
        cumulative.append(cumulative[-1] + step)
    perimeter = cumulative[-1] + _distance(polygon[-1], polygon[0])
    return tuple(cumulative), perimeter


def simplify_ring(
    polygon: Sequence[Point],
    budget: int,
) -> tuple[tuple[Point, ...], float]:
    """Sample ``polygon`` down to at most ``budget`` original vertices.

    The spacing is the closed perimeter divided by ``budget``, in the same
    unit as ``polygon``. A ring that already fits is returned with spacing
    ``0.0``. Vertices are not invented.
    """
    points = tuple(polygon)
    count = len(points)
    if count <= budget:
        return points, 0.0
    cumulative, perimeter = _closed_cumulative(points)
    if perimeter == 0.0:
        return points[:budget], 0.0
    spacing = perimeter / budget
    kept: list[int] = []
    cursor = 0
    for sample in range(budget):
        target = sample * spacing
        while cursor + 1 < count and cumulative[cursor + 1] <= target:
            cursor += 1
        choice = cursor
        if cursor + 1 < count:
            before = target - cumulative[cursor]
            after = cumulative[cursor + 1] - target
            if after < before:
                choice = cursor + 1
        if not kept or kept[-1] != choice:
            kept.append(choice)
    if len(kept) >= 2 and kept[-1] == 0:
        kept.pop()
    if len(kept) < 3:
        kept = [0, count // 3, (2 * count) // 3]
    return tuple(points[index] for index in kept), spacing


def _chords(polygon: Sequence[Point], minimum: float) -> tuple[Chord, ...]:
    count = len(polygon)
    kept: list[Chord] = []
    for index, start in enumerate(polygon):
        end = polygon[(index + 1) % count]
        length = math.hypot(end[0] - start[0], end[1] - start[1])
        if length == 0.0 or length < minimum:
            continue
        kept.append((start, end))
    return tuple(kept)


def _envelope(
    source_hashes: Sequence[str],
    decoder_name: str,
    decoder_version: str,
    parameters: dict[str, object],
    code_version: str,
) -> ProvenanceEnvelope:
    return ProvenanceEnvelope.create(
        source_hashes=source_hashes,
        parameters=parameters,
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
    )


def _parameters(
    *,
    pixel: bool,
    minimum: float,
    budget: int | None,
    spacing: float | None,
) -> dict[str, object]:
    if pixel:
        parameters: dict[str, object] = {
            "descriptor": DESCRIPTOR,
            "length_unit": "px",
            "minimum_edge_length_px": minimum,
        }
    else:
        parameters = {
            "descriptor": DESCRIPTOR,
            "minimum_edge_length_mm": minimum,
        }
    if budget is not None:
        parameters["contour_vertex_budget"] = budget
        parameters["contour_spacing"] = spacing
    return parameters


def _require_traceable_outline(
    outline: object,
    envelope: ProvenanceEnvelope | None,
    source_hashes: Sequence[str] | None,
    decoder_name: str | None,
    decoder_version: str | None,
) -> tuple[FragmentOutlineRevision, tuple[str, ...], str, str]:
    """Return the outline and the source citation its chord run keeps.

    A machine outline cites its own envelope. A human outline has no machine
    envelope (ADR 0013, ADR 0025); the caller supplies the source hashes and
    the decoder name and version, and the chord run keeps its own envelope
    citing them.
    """
    if not isinstance(outline, FragmentOutlineRevision):
        raise TypeError("A chord run traces a FragmentOutlineRevision.")
    if outline.epistemic_class != "interpretation":
        raise ValueError("An outline's epistemic class is interpretation.")
    if outline.producer == "machine":
        if not isinstance(envelope, ProvenanceEnvelope):
            raise TypeError("The outline envelope is a ProvenanceEnvelope.")
        if outline.provenance_id != envelope.id:
            raise ValueError("A chord run traces a machine outline and its envelope.")
        return (
            outline,
            envelope.source_hashes,
            envelope.decoder_name,
            envelope.decoder_version,
        )
    if envelope is not None:
        raise ValueError("A human outline has no machine envelope.")
    if source_hashes is None or decoder_name is None or decoder_version is None:
        raise ValueError("A human outline trace cites the source hash and the decoder.")
    hashes = tuple(source_hashes)
    if not hashes:
        raise ValueError("A human outline trace cites at least one source hash.")
    return outline, hashes, decoder_name, decoder_version


def _require_machine_outline(
    outline: object,
    envelope: object,
) -> tuple[FragmentOutlineRevision, ProvenanceEnvelope]:
    """Return a machine outline and its envelope.

    Kept for ``prw.edge_arc``, which traces machine outlines only. A human
    outline is refused here; the chord run path uses
    ``_require_traceable_outline``.
    """
    if not isinstance(envelope, ProvenanceEnvelope):
        raise TypeError("The outline envelope is a ProvenanceEnvelope.")
    stored, _hashes, _name, _version = _require_traceable_outline(
        outline, envelope, None, None, None
    )
    if stored.producer != "machine":
        raise ValueError("A chord run traces a machine outline and its envelope.")
    return stored, envelope


@dataclass(frozen=True, slots=True)
class ChordEdges:
    """One completed ``edge_chord`` run and the edges it inserted.

    An empty ``edges`` tuple is a completed run whose outline had no usable
    side. See stage 4 in ``docs/ALGORITHM.md``.
    """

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
            cites_run = (
                edge.run_id == self.run.id
                and edge.provenance_id == self.run.provenance.id
            )
            if not cites_run:
                raise ValueError("The edge run_id is the completed run.")
            if edge.outline_revision_id != self.outline.id:
                raise ValueError("The edge is scoped to this outline revision.")
            if edge.frame_id != self.frame.id:
                raise ValueError("The edge frame is the outline frame.")
            if edge.epistemic_class != "interpretation" or edge.producer != "machine":
                raise ValueError("A chord edge is a machine interpretation.")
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


@dataclass(frozen=True, slots=True)
class FailedEdgeChord:
    """A failed run whose frame does not match the length unit. No edge is stored.

    ``run.attempt_id`` is set. The run id is not the id a later completed
    run of the same inputs would take. See stage 4 in ``docs/ALGORITHM.md``.
    """

    run: AlgorithmRun
    outline: FragmentOutlineRevision

    def __post_init__(self) -> None:
        if self.run.status != "failed" or self.run.attempt_id is None:
            raise ValueError("A mismatched frame stores a failed run and attempt_id.")
        completed = content_id(run_id_inputs(self.run.provenance, "completed", None))
        if self.run.id == completed:
            raise ValueError(
                "A failed run id is not the completed id of the same inputs."
            )
        if (
            self.run.join_ids
            or self.run.assembly_ids
            or self.run.reading_ids
            or self.run.line_ids
            or self.run.line_order_ids
        ):
            raise ValueError("A failed edge run emits no join.")


class EdgeChordLog:
    """In-memory chord runs. ``AlgorithmRun`` does not gain ``edge_ids``.

    A repeated completed run returns the stored edges. The edge ``run_id``
    groups those edges with the run.
    """

    def __init__(self) -> None:
        self._runs: list[AlgorithmRun] = []
        self._completed: dict[uuid.UUID, ChordEdges] = {}
        self._edges = EdgeArcLog()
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
        envelope: ProvenanceEnvelope | None,
        *,
        minimum_edge_length_mm: object | None = None,
        minimum_edge_length_px: object | None = None,
        contour_vertex_budget: int | None = None,
        code_version: str,
        recorded_at: str,
        source_hashes: Sequence[str] | None = None,
        decoder_name: str | None = None,
        decoder_version: str | None = None,
    ) -> ChordEdges | FailedEdgeChord:
        """Trace ``outline`` into chord edges, or record a failed run.

        Exactly one minimum is set. ``minimum_edge_length_mm`` traces a
        ``fragment_local_mm`` outline. ``minimum_edge_length_px`` traces a
        ``source_pixels`` outline and does not write a calibration. A frame
        that does not match that minimum fails the run and emits no edge.
        A side shorter than the minimum is omitted, as is a side of length
        zero. ``contour_vertex_budget`` samples the ring first. The outline
        object is not modified.

        A machine outline cites its own envelope. A human outline passes
        ``envelope=None`` and supplies ``source_hashes``, ``decoder_name``,
        and ``decoder_version``; the chord run keeps its own envelope.
        """
        stored_outline, hashes, dec_name, dec_version = _require_traceable_outline(
            outline,
            envelope,
            source_hashes,
            decoder_name,
            decoder_version,
        )
        if not isinstance(frame, CoordinateFrame):
            raise TypeError("The outline frame is a CoordinateFrame.")
        pixel = _one_minimum(minimum_edge_length_mm, minimum_edge_length_px)
        if pixel:
            minimum = _minimum(minimum_edge_length_px, "minimum_edge_length_px")
            expected = "source_pixels"
        else:
            minimum = _minimum(minimum_edge_length_mm, "minimum_edge_length_mm")
            expected = "fragment_local_mm"
        budget = _budget(contour_vertex_budget)
        polygon = stored_outline.polygon
        spacing: float | None = None
        if budget is not None:
            polygon, spacing = simplify_ring(polygon, budget)
        edge_envelope = _envelope(
            hashes,
            dec_name,
            dec_version,
            _parameters(
                pixel=pixel,
                minimum=minimum,
                budget=budget,
                spacing=spacing,
            ),
            _require_text(code_version, "code_version"),
        )
        completed_id = content_id(run_id_inputs(edge_envelope, "completed", None))
        stored = self._completed.get(completed_id)
        if stored is not None:
            return stored
        if frame.kind != expected:
            return self._fail(edge_envelope, stored_outline, recorded_at)
        if stored_outline.frame_id != frame.id:
            raise ValueError("The outline cites the edge frame.")
        return self._succeed(
            edge_envelope,
            stored_outline,
            frame,
            _chords(polygon, minimum),
            recorded_at,
        )

    def build_tractable(
        self,
        outline: FragmentOutlineRevision,
        frame: CoordinateFrame,
        envelope: ProvenanceEnvelope | None,
        *,
        code_version: str,
        recorded_at: str,
        minimum_edge_length_mm: object | None = None,
        minimum_edge_length_px: object | None = None,
        vertex_budget: int = CONTOUR_VERTEX_BUDGET,
        source_hashes: Sequence[str] | None = None,
        decoder_name: str | None = None,
        decoder_version: str | None = None,
    ) -> ChordEdges | FailedEdgeChord:
        """Trace ``outline``, subsampling when the chord count exceeds the budget.

        The first trace omits the census parameters. A result within
        ``vertex_budget`` is that trace, so a short outline keeps the
        parameter blob of ``build``. A longer result is traced again with
        ``contour_vertex_budget``.
        """
        traced = self.build(
            outline,
            frame,
            envelope,
            minimum_edge_length_mm=minimum_edge_length_mm,
            minimum_edge_length_px=minimum_edge_length_px,
            code_version=code_version,
            recorded_at=recorded_at,
            source_hashes=source_hashes,
            decoder_name=decoder_name,
            decoder_version=decoder_version,
        )
        if isinstance(traced, FailedEdgeChord) or len(traced.edges) <= vertex_budget:
            return traced
        return EdgeChordLog().build(
            outline,
            frame,
            envelope,
            minimum_edge_length_mm=minimum_edge_length_mm,
            minimum_edge_length_px=minimum_edge_length_px,
            contour_vertex_budget=vertex_budget,
            code_version=code_version,
            recorded_at=recorded_at,
            source_hashes=source_hashes,
            decoder_name=decoder_name,
            decoder_version=decoder_version,
        )

    def _fail(
        self,
        envelope: ProvenanceEnvelope,
        outline: FragmentOutlineRevision,
        recorded_at: str,
    ) -> FailedEdgeChord:
        run = AlgorithmRun.create(envelope, status="failed", started_at=recorded_at)
        self._runs.append(run)
        return FailedEdgeChord(run=run, outline=outline)

    def _succeed(
        self,
        envelope: ProvenanceEnvelope,
        outline: FragmentOutlineRevision,
        frame: CoordinateFrame,
        chords: tuple[Chord, ...],
        recorded_at: str,
    ) -> ChordEdges:
        run = AlgorithmRun.create(envelope, status="completed", started_at=recorded_at)
        edges: list[EdgeArc] = []
        proposed: list[StatusEvent] = []
        for geometry in chords:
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
        result = ChordEdges(
            run=run,
            outline=outline,
            frame=frame,
            edges=tuple(edges),
            proposed=tuple(proposed),
        )
        self._runs.append(run)
        self._completed[run.id] = result
        return result
