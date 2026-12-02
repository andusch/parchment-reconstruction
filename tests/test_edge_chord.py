"""Synthetic millimetre chords and one pixel-frame outline."""

import dataclasses
import inspect
import json
import math
import time
import uuid
from pathlib import Path

import pytest

from prw.edge_chord import (
    ALGORITHM_NAME,
    ALGORITHM_VERSION,
    CONTOUR_VERTEX_BUDGET,
    ChordEdges,
    EdgeChordLog,
    FailedEdgeChord,
    simplify_ring,
)
from prw.frames import CoordinateFrame
from prw.identity import ABSENT, content_id, hash_value
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.pairwise_join import (
    FailedPairwiseJoin,
    FragmentChords,
    PairwiseJoinLog,
    PairwiseJoins,
)
from prw.provenance import AlgorithmRun, ProvenanceEnvelope, run_id_inputs

_RECORDED = "2020-01-01T00:00:00Z"
_SQUARE = ((0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0))
_RECTANGLE = ((0.0, 0.0), (4.0, 0.0), (4.0, 1.0), (0.0, 1.0))
_ZERO = ((0.0, 0.0), (3.0, 0.0), (3.0, 0.0), (0.0, 2.0))


def _outline_envelope() -> ProvenanceEnvelope:
    return ProvenanceEnvelope.create(
        source_hashes=(hash_value(b"synthetic-source"),),
        parameters={"pixels_per_mm": 10},
        algorithm_name="caller_supplied_scale",
        algorithm_version="1",
        code_version="outline123",
        decoder_name="tiff",
        decoder_version="1",
    )


def _outline(
    envelope: ProvenanceEnvelope,
    frame: CoordinateFrame,
    polygon: tuple[tuple[float, float], ...],
) -> FragmentOutlineRevision:
    run = AlgorithmRun.create(envelope, status="completed", started_at=_RECORDED)
    return FragmentOutlineRevision.create(
        fragment_id=frame.owner_id,
        frame_id=frame.id,
        polygon=polygon,
        run_id=run.id,
        provenance_id=envelope.id,
    )


def _local(polygon: tuple[tuple[float, float], ...]) -> CoordinateFrame:
    return CoordinateFrame.fragment_local_mm(
        owner_id=uuid.uuid4(),
        establishing_outline_revision_id=uuid.uuid4(),
        polygon=polygon,
    )


def _build(
    log: EdgeChordLog,
    outline: FragmentOutlineRevision,
    frame: CoordinateFrame,
    envelope: ProvenanceEnvelope,
    *,
    minimum: float,
) -> ChordEdges | FailedEdgeChord:
    return log.build(
        outline,
        frame,
        envelope,
        minimum_edge_length_mm=minimum,
        code_version="abc123",
        recorded_at=_RECORDED,
    )


def test_quadrilateral_yields_four_chords_including_the_closing_side() -> None:
    envelope = _outline_envelope()
    frame = _local(_SQUARE)
    outline = _outline(envelope, frame, _SQUARE)
    log = EdgeChordLog()
    result = _build(log, outline, frame, envelope, minimum=2.0)
    assert isinstance(result, ChordEdges)
    assert tuple(edge.geometry for edge in result.edges) == (
        ((0.0, 0.0), (2.0, 0.0)),
        ((2.0, 0.0), (2.0, 2.0)),
        ((2.0, 2.0), (0.0, 2.0)),
        ((0.0, 2.0), (0.0, 0.0)),
    )
    assert [event.status for event in result.proposed] == ["proposed"] * 4
    content = result.run.provenance.content_mapping()
    assert result.run.provenance.algorithm_name == ALGORITHM_NAME
    assert result.run.provenance.algorithm_version == ALGORITHM_VERSION
    assert content["parameter_blob"] == (
        '{"descriptor":"chord","minimum_edge_length_mm":2.0}'
    )
    assert content["parameter_hash"] == hash_value(content["parameter_blob"].encode())
    assert content["parameter_hash"].startswith("sha256:")
    assert content["model_hash"] == ABSENT
    assert "random_seed" not in content
    assert content["source_hashes"] == envelope.source_hashes
    assert content["decoder_name"] == envelope.decoder_name
    assert content["decoder_version"] == envelope.decoder_version
    assert content["code_version"] == "abc123"
    assert result.run.join_ids == ()
    assert "edge_ids" not in {field.name for field in dataclasses.fields(AlgorithmRun)}
    repeated = _build(log, outline, frame, envelope, minimum=2.0)
    assert repeated is result
    fresh = _build(EdgeChordLog(), outline, frame, envelope, minimum=2.0)
    assert isinstance(fresh, ChordEdges)
    assert fresh.run.id == result.run.id
    assert [edge.id for edge in fresh.edges] == [edge.id for edge in result.edges]
    assert repeated.edges[0].id == content_id(
        [result.run.id, outline.id, result.edges[0].geometry]
    )


def test_short_side_and_zero_length_side_are_omitted() -> None:
    envelope = _outline_envelope()
    frame = _local(_RECTANGLE)
    outline = _outline(envelope, frame, _RECTANGLE)
    short = _build(EdgeChordLog(), outline, frame, envelope, minimum=2.0)
    assert isinstance(short, ChordEdges)
    assert tuple(edge.geometry for edge in short.edges) == (
        ((0.0, 0.0), (4.0, 0.0)),
        ((4.0, 1.0), (0.0, 1.0)),
    )
    zero_frame = _local(_ZERO)
    zero_outline = _outline(envelope, zero_frame, _ZERO)
    zero = _build(EdgeChordLog(), zero_outline, zero_frame, envelope, minimum=0.0)
    assert isinstance(zero, ChordEdges)
    assert ((3.0, 0.0), (3.0, 0.0)) not in tuple(edge.geometry for edge in zero.edges)
    assert len(zero.edges) == 3
    with pytest.raises(ValueError, match="minimum_edge_length_mm"):
        _build(EdgeChordLog(), outline, frame, envelope, minimum=-0.1)


def test_empty_completed_run_leaves_the_outline_unchanged() -> None:
    envelope = _outline_envelope()
    frame = _local(_SQUARE)
    outline = _outline(envelope, frame, _SQUARE)
    polygon = outline.polygon
    log = EdgeChordLog()
    result = _build(log, outline, frame, envelope, minimum=10.0)
    assert isinstance(result, ChordEdges)
    assert result.edges == ()
    assert result.proposed == ()
    assert result.run.status == "completed"
    assert result.run.attempt_id is None
    assert result.outline is outline
    assert outline.polygon == polygon == _SQUARE
    assert log.edges == ()
    assert result.run.join_ids == ()


def test_pixel_frame_fails_under_its_own_id() -> None:
    envelope = _outline_envelope()
    pixels = CoordinateFrame.source_pixels(owner_id=uuid.uuid4())
    outline = _outline(envelope, pixels, _SQUARE)
    polygon = outline.polygon
    log = EdgeChordLog()
    failed = _build(log, outline, pixels, envelope, minimum=0.0)
    assert isinstance(failed, FailedEdgeChord)
    assert failed.run.status == "failed"
    assert failed.run.attempt_id is not None
    assert failed.outline is outline
    assert outline.polygon == polygon
    assert log.edges == ()
    completed_same_inputs = content_id(
        run_id_inputs(failed.run.provenance, "completed", None)
    )
    assert failed.run.id != completed_same_inputs
    local = _local(_SQUARE)
    millimetre = _outline(envelope, local, _SQUARE)
    completed = _build(EdgeChordLog(), millimetre, local, envelope, minimum=0.0)
    assert isinstance(completed, ChordEdges)
    assert failed.run.id != completed.run.id
    page = CoordinateFrame.page_global_mm(owner_id=outline.fragment_id)
    page_outline = _outline(envelope, page, _SQUARE)
    page_failed = _build(EdgeChordLog(), page_outline, page, envelope, minimum=0.0)
    assert isinstance(page_failed, FailedEdgeChord)
    assert page_failed.run.attempt_id is not None


def _pixel_outline(
    polygon: tuple[tuple[float, float], ...],
) -> tuple[FragmentOutlineRevision, CoordinateFrame, ProvenanceEnvelope]:
    envelope = ProvenanceEnvelope.create(
        source_hashes=(hash_value(b"pixel-source"),),
        parameters={"foreground_threshold": 1},
        algorithm_name="fragment_outline",
        algorithm_version="1",
        code_version="outline123",
        decoder_name="tiff",
        decoder_version="1",
    )
    frame = CoordinateFrame.source_pixels(owner_id=uuid.uuid4())
    return _outline(envelope, frame, polygon), frame, envelope


def _circle(count: int) -> tuple[tuple[float, float], ...]:
    return tuple(
        (
            80.0 + 60.0 * math.cos(2.0 * math.pi * index / count),
            80.0 + 60.0 * math.sin(2.0 * math.pi * index / count),
        )
        for index in range(count)
    )


def test_pixel_chords_keep_the_pixel_unit_and_a_short_ring_is_unchanged() -> None:
    outline, frame, envelope = _pixel_outline(_SQUARE)
    traced = EdgeChordLog().build(
        outline,
        frame,
        envelope,
        minimum_edge_length_px=0.0,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    assert isinstance(traced, ChordEdges)
    assert traced.frame.kind == "source_pixels"
    assert traced.frame.unit == "px"
    assert len(traced.edges) == 4
    blob = json.loads(traced.run.provenance.parameter_blob)
    assert blob == {
        "descriptor": "chord",
        "length_unit": "px",
        "minimum_edge_length_px": 0.0,
    }
    assert "minimum_edge_length_mm" not in traced.run.provenance.parameter_blob
    assert "pixels_per_mm" not in traced.run.provenance.parameter_blob
    same = EdgeChordLog().build_tractable(
        outline,
        frame,
        envelope,
        minimum_edge_length_px=0.0,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    assert isinstance(same, ChordEdges)
    assert same.run.id == traced.run.id
    local = _local(_SQUARE)
    millimetre = _outline(_outline_envelope(), local, _SQUARE)
    capped = EdgeChordLog().build_tractable(
        millimetre,
        local,
        _outline_envelope(),
        minimum_edge_length_mm=2.0,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    assert isinstance(capped, ChordEdges)
    assert capped.run.provenance.parameter_blob == (
        '{"descriptor":"chord","minimum_edge_length_mm":2.0}'
    )


def test_a_dense_ring_is_subsampled_and_ranks_in_bounded_time() -> None:
    polygon = _circle(3000)
    simplified, spacing = simplify_ring(polygon, CONTOUR_VERTEX_BUDGET)
    assert len(simplified) <= CONTOUR_VERTEX_BUDGET
    assert len(simplified) >= 3
    assert spacing > 0.0
    assert set(simplified).issubset(set(polygon))
    outline, frame, envelope = _pixel_outline(polygon)
    dense = EdgeChordLog().build(
        outline,
        frame,
        envelope,
        minimum_edge_length_px=0.0,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    assert isinstance(dense, ChordEdges)
    assert len(dense.edges) == 3000
    assert "contour_vertex_budget" not in dense.run.provenance.parameter_blob
    tractable = EdgeChordLog().build_tractable(
        outline,
        frame,
        envelope,
        minimum_edge_length_px=0.0,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    assert isinstance(tractable, ChordEdges)
    assert len(tractable.edges) <= CONTOUR_VERTEX_BUDGET
    blob = json.loads(tractable.run.provenance.parameter_blob)
    assert blob["contour_vertex_budget"] == CONTOUR_VERTEX_BUDGET
    assert blob["length_unit"] == "px"
    assert blob["contour_spacing"] > 0.0
    other_polygon = tuple((point[0] + 200.0, point[1]) for point in polygon)
    other, other_frame, other_envelope = _pixel_outline(other_polygon)
    other_traced = EdgeChordLog().build_tractable(
        other,
        other_frame,
        other_envelope,
        minimum_edge_length_px=0.0,
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    assert isinstance(other_traced, ChordEdges)
    project = uuid.uuid4()
    started = time.monotonic()
    ranked = PairwiseJoinLog().propose(
        (
            FragmentChords(
                fragment=Fragment.catalogued(project_id=project, label="left"),
                frame=tractable.frame,
                edges=tractable.edges,
                envelope=tractable.run.provenance,
                outline=polygon,
            ),
            FragmentChords(
                fragment=Fragment.catalogued(project_id=project, label="right"),
                frame=other_traced.frame,
                edges=other_traced.edges,
                envelope=other_traced.run.provenance,
                outline=other_polygon,
            ),
        ),
        code_version="abc123",
        recorded_at=_RECORDED,
    )
    elapsed = time.monotonic() - started
    assert isinstance(ranked, PairwiseJoins)
    assert not isinstance(ranked, FailedPairwiseJoin)
    assert ranked.joins
    assert len(ranked.joins) <= CONTOUR_VERTEX_BUDGET * CONTOUR_VERTEX_BUDGET * 2
    # The circle's hull is the slow part of this fixture. The bound is still
    # seconds, and the join count shows the 3000-side ring was not paired.
    assert elapsed < 30.0
    parsed = json.loads(ranked.run.provenance.parameter_blob)
    assert parsed["length_unit"] == "px"
    assert "pixels_per_mm" not in ranked.run.provenance.parameter_blob
    assert outline.polygon == polygon


def test_module_does_not_reference_labels_json() -> None:
    import prw.edge_chord as edge_chord

    source = Path(inspect.getfile(edge_chord)).read_text(encoding="utf-8")
    assert "labels.json" not in source
    assert "JoinHypothesis" not in source
