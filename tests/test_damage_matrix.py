"""Focused synthetic fixtures for the Mangalia damage/missing-data matrix."""

from __future__ import annotations

import json
import struct
import uuid
from pathlib import Path

from prw.frames import CoordinateFrame
from prw.gaps import GapRegion
from prw.identity import hash_value
from prw.ingest import IntegrityFailure, UnsupportedMediaType
from prw.joins import EdgeArc
from prw.lossless_tiff import TiffDecodeFailure
from prw.outlines import Fragment, FragmentOutlineRevision, OutlineRevisionLog
from prw.pairwise_join import FragmentChords, PairwiseJoinLog, PairwiseJoins
from prw.provenance import (
    AlgorithmRun,
    AssemblyContent,
    ProvenanceEnvelope,
    StatusStream,
)
from prw.scale import (
    CalibrationObservation,
    CalibrationTransform,
    ScaleLog,
    UnscaledOutline,
)
from prw.segment import (
    NOT_ABOVE_FRAME_SPLIT,
    FailedSegmentation,
    SegmentationLog,
    SegmentedOutline,
)
from prw.synthetic_tear import (
    TIFF_WIDTH_OFFSET,
    _uncompressed_grayscale_tiff,
    generate_synthetic_leaf,
)
from prw.validation import ValidationLog

_RECORDED = "2020-01-01T00:00:00Z"


def _raster(
    width: int,
    height: int,
    foreground: set[tuple[int, int]],
    *,
    background: int = 0,
    level: int = 255,
) -> bytes:
    samples = bytearray([background]) * (width * height)
    for x_coord, y_coord in foreground:
        samples[y_coord * width + x_coord] = level
    return _uncompressed_grayscale_tiff(width, height, bytes(samples))


def _rectangle(
    width: int = 8,
    height: int = 8,
    *,
    x0: int = 1,
    y0: int = 2,
    x1: int = 4,
    y1: int = 4,
) -> bytes:
    return _raster(
        width,
        height,
        {
            (x_coord, y_coord)
            for x_coord in range(x0, x1 + 1)
            for y_coord in range(y0, y1 + 1)
        },
    )


def _segment(
    payload: bytes | bytearray,
    *,
    expected_hash: str | None = None,
    mount: str | None = None,
    treatment: str | None = None,
) -> tuple[object, SegmentationLog]:
    log = SegmentationLog()
    result = log.segment(
        payload,
        project_id=uuid.uuid4(),
        label="matrix-fragment",
        foreground_threshold=1,
        code_version="matrix-code",
        recorded_at=_RECORDED,
        expected_hash=expected_hash,
        enclosed_background_treatment=treatment,
        border_mount_treatment=mount,
    )
    return result, log


def _parameters(result: object) -> dict[str, object]:
    run = getattr(result, "run", None)
    assert run is not None
    envelope = run.provenance
    assert isinstance(envelope, ProvenanceEnvelope)
    loaded = json.loads(envelope.parameter_blob)
    assert isinstance(loaded, dict)
    return loaded


def test_matrix_checksum_mismatch_stops_all_derived_work() -> None:
    payload = _rectangle()
    result, log = _segment(payload, expected_hash=hash_value(b"different"))
    assert isinstance(result, IntegrityFailure)
    assert result.presented_hash == hash_value(payload)
    assert log.runs == ()
    assert log.outlines == ()
    assert not isinstance(result, FragmentOutlineRevision)


def test_matrix_scale_absent_stays_in_source_pixels() -> None:
    result, _log = _segment(_rectangle())
    assert isinstance(result, SegmentedOutline)
    assert result.frame.kind == "source_pixels"
    assert result.frame.unit == "px"
    assert "pixels_per_mm" not in _parameters(result)
    scaled = ScaleLog().apply(
        result.outline,
        result.frame,
        None,
        source_hashes=result.run.provenance.source_hashes,
        code_version="matrix-code",
        decoder_name=result.run.provenance.decoder_name,
        decoder_version=result.run.provenance.decoder_version,
        recorded_at=_RECORDED,
    )
    assert isinstance(scaled, UnscaledOutline)
    assert scaled.outline.frame_id == result.frame.id
    assert not hasattr(scaled, "observation")


def test_matrix_multiple_components_are_separate_review_candidates() -> None:
    payload = _raster(
        10,
        6,
        {
            (x_coord, y_coord)
            for x_coord, y_coord in (
                *((x, y) for x in range(1, 3) for y in range(1, 3)),
                *((x, y) for x in range(7, 9) for y in range(3, 5)),
            )
        },
    )
    result, log = _segment(payload)
    assert isinstance(result, FailedSegmentation)
    assert result.kind == "multiple_components"
    assert log.outlines == ()
    analysis = _parameters(result)["segmentation_analysis"]
    assert isinstance(analysis, dict)
    assert analysis["status"] == "partial"
    regions = analysis["candidate_regions"]
    assert isinstance(regions, list) and len(regions) == 2
    assert all(isinstance(region, dict) for region in regions)
    assert all("candidate_outline_px" in region for region in regions)
    assert regions[0]["bounds_px"] != regions[1]["bounds_px"]
    assert analysis["invented_support"] is False
    assert analysis["invented_ink"] is False


def test_matrix_damage_preserves_crack_hole_erosion_and_mount_uncertainty() -> None:
    hole = _raster(
        9,
        9,
        {
            (x_coord, y_coord)
            for x_coord in range(1, 8)
            for y_coord in range(1, 8)
            if (x_coord, y_coord) != (4, 4)
        },
    )
    holed, hole_log = _segment(hole)
    assert isinstance(holed, FailedSegmentation)
    assert holed.kind == "hole"
    assert hole_log.outlines == ()
    hole_analysis = _parameters(holed)["segmentation_analysis"]
    assert isinstance(hole_analysis, dict)
    enclosed = hole_analysis["enclosed_background_regions"]
    assert isinstance(enclosed, list) and len(enclosed) == 1
    assert enclosed[0]["role"] == "preserved_damage_region"
    assert hole_analysis["damage_preserved"] is True

    cracked = _raster(
        11,
        9,
        {
            (x_coord, y_coord)
            for x_coord in range(2, 9)
            for y_coord in range(2, 7)
            if not (x_coord == 5 and y_coord in {2, 3, 4})
        },
    )
    cracked_result, _ = _segment(cracked)
    assert isinstance(cracked_result, SegmentedOutline)
    assert len(cracked_result.outline.polygon) > 4
    cracked_analysis = _parameters(cracked_result)["segmentation_analysis"]
    assert isinstance(cracked_analysis, dict)
    cracked_uncertainty = cracked_analysis["uncertainty"]
    assert isinstance(cracked_uncertainty, dict)
    assert cracked_uncertainty["boundary_uncertainty_px"] == 1.0
    assert "human_outline_correction" in cracked_uncertainty["alternatives"]
    assert cracked_result.run.provenance.source_hashes == (hash_value(cracked),)

    eroded = _raster(
        12,
        9,
        {
            (x_coord, y_coord)
            for y_coord in range(1, 8)
            for x_coord in range(1, 6 + (y_coord % 3))
        },
    )
    eroded_result, _ = _segment(eroded)
    assert isinstance(eroded_result, SegmentedOutline)
    eroded_analysis = _parameters(eroded_result)["segmentation_analysis"]
    assert isinstance(eroded_analysis, dict)
    uncertainty = eroded_analysis["uncertainty"]
    assert isinstance(uncertainty, dict)
    assert uncertainty["boundary_uncertainty_px"] == 1.0
    assert "human_outline_correction" in uncertainty["alternatives"]

    revision_log = OutlineRevisionLog()
    status = StatusStream()
    revision_log.insert(
        status,
        eroded_result.outline,
        recorded_at=_RECORDED,
        actor="matrix-code",
    )
    corrected_polygon = tuple(
        (x_coord + 0.5, y_coord) for x_coord, y_coord in eroded_result.outline.polygon
    )
    correction = eroded_result.outline.correct(
        corrected_polygon,
        operator_id="scholar-1",
        session_id="matrix-review-1",
    )
    revision_log.insert(
        status,
        correction,
        recorded_at=_RECORDED,
        actor="scholar-1",
    )
    assert correction.epistemic_class == "interpretation"
    assert correction.producer == "human"
    assert correction.supersedes_id == eroded_result.outline.id
    assert revision_log.by_id(eroded_result.outline.id).polygon != corrected_polygon
    assert revision_log.by_id(correction.id).polygon == corrected_polygon
    assert status.current_status(correction.id) == "proposed"

    mounted = _raster(
        11,
        9,
        {(x, y) for x in range(2, 8) for y in range(2, 7)},
        background=20,
        level=180,
    )
    mounted_result, _ = _segment(mounted, mount=NOT_ABOVE_FRAME_SPLIT)
    assert isinstance(mounted_result, SegmentedOutline)
    mount_parameters = _parameters(mounted_result)["segmentation_analysis"]
    assert isinstance(mount_parameters, dict)
    assert mount_parameters["treatment_effect"] == "caller_requested"
    source = mount_parameters["source_mask_before_treatment"]
    assert isinstance(source, dict)
    source_regions = source["candidate_regions"]
    assert isinstance(source_regions, list) and source_regions
    assert source_regions[0]["touches_frame"] is True
    assert mounted_result.outline.polygon[0] != (0.0, 0.0)


def test_matrix_fragment_missing_records_unplaced_and_gap_hypotheses(
    tmp_path: Path,
) -> None:
    leaf = generate_synthetic_leaf(
        tmp_path / "benchmarks",
        images_dir=tmp_path / "images",
        missing_fragment_percentage=0.25,
        edge_erosion=0.0,
        rotation=0.0,
        lighting_variation=0.0,
        random_seed=11,
        code_version="matrix-code",
    )
    assert len(leaf.fragments) == 3
    missing_id = uuid.uuid4()
    assembly = AssemblyContent.create(
        page_frame_id=leaf.page_frame.id,
        producer="human",
        unplaced_fragment_ids=(missing_id,),
    )
    assert assembly.placements == ()
    assert assembly.unplaced_fragment_ids == (missing_id,)
    gap = GapRegion.create(
        assembly_id=assembly.id,
        geometry=((0.0, 0.0), (4.0, 0.0), (4.0, 4.0)),
        extent=((0.0, 0.0), (4.0, 4.0)),
        uncertainty=2.0,
        frame_id=leaf.page_frame.id,
        producer="human",
    )
    assert gap.epistemic_class == "hypothesis"
    assert gap.assembly_id == assembly.id
    assert gap.extent != ((0.0, 0.0), (100.0, 140.0))


def test_matrix_unsupported_and_corrupt_inputs_have_visible_provenance() -> None:
    unsupported, unsupported_log = _segment(b"not-a-tiff")
    assert isinstance(unsupported, UnsupportedMediaType)
    unsupported_envelope = getattr(unsupported, "provenance", None)
    assert isinstance(unsupported_envelope, ProvenanceEnvelope)
    assert unsupported_envelope.source_hashes == (hash_value(b"not-a-tiff"),)
    assert (
        json.loads(unsupported_envelope.parameter_blob)["segmentation_analysis"][
            "input_failure"
        ]["stage"]
        == "ingest"
    )
    assert unsupported_log.outlines == ()

    compressed = bytearray(_rectangle())
    struct.pack_into("<H", compressed, TIFF_WIDTH_OFFSET + 3 * 12, 7)
    corrupt, corrupt_log = _segment(compressed)
    assert isinstance(corrupt, TiffDecodeFailure)
    assert corrupt.kind == "jpeg_compression"
    corrupt_envelope = getattr(corrupt, "provenance", None)
    assert isinstance(corrupt_envelope, ProvenanceEnvelope)
    assert (
        json.loads(corrupt_envelope.parameter_blob)["segmentation_analysis"][
            "input_failure"
        ]["stage"]
        == "decode"
    )
    assert corrupt_log.runs == ()
    assert corrupt_log.outlines == ()


type Point = tuple[float, float]
type Polygon = tuple[Point, ...]
type Chord = tuple[Point, Point]


def _pool_fragment(
    project_id: uuid.UUID,
    label: str,
    polygon: Polygon,
    chord: Chord,
) -> FragmentChords:
    fragment = Fragment.catalogued(project_id=project_id, label=label)
    envelope = ProvenanceEnvelope.create(
        source_hashes=(hash_value(label.encode()),),
        parameters={"descriptor": "chord", "minimum_edge_length_mm": 0.0},
        algorithm_name="edge_chord",
        algorithm_version="1",
        code_version="matrix-edge",
        decoder_name="synthetic_uncompressed_tiff",
        decoder_version="1",
    )
    frame = CoordinateFrame.fragment_local_mm(
        owner_id=fragment.id,
        establishing_outline_revision_id=uuid.uuid4(),
        polygon=polygon,
    )
    outline_run = AlgorithmRun.create(
        envelope, status="completed", started_at=_RECORDED
    )
    outline = FragmentOutlineRevision.create(
        fragment_id=fragment.id,
        frame_id=frame.id,
        polygon=polygon,
        run_id=outline_run.id,
        provenance_id=envelope.id,
    )
    edge_run = AlgorithmRun.create(envelope, status="completed", started_at=_RECORDED)
    edge = EdgeArc.create(
        outline_revision_id=outline.id,
        frame=frame,
        geometry=chord,
        run_id=edge_run.id,
        provenance_id=envelope.id,
    )
    source_id = uuid.uuid4()
    pixels = CoordinateFrame.source_pixels(owner_id=source_id)
    transform = CalibrationTransform.create(
        source_image_id=source_id,
        from_frame_id=pixels.id,
        to_frame_id=frame.id,
        translation_x=0.0,
        translation_y=0.0,
        uniform_scale=1.0,
        producer="human",
    )
    observation = CalibrationObservation.create(
        source_image_id=source_id,
        producer="human",
        pixels_per_mm=1.0,
        uncertainty=0.0,
        frame_id=pixels.id,
        transform_id=transform.id,
        provenance_id=None,
    )
    return FragmentChords(
        fragment=fragment,
        frame=frame,
        edges=(edge,),
        envelope=envelope,
        observation=observation,
        transform=transform,
        outline=polygon,
    )


def _propose(pool: tuple[FragmentChords, ...]) -> PairwiseJoins:
    result = PairwiseJoinLog().propose(
        pool, code_version="matrix-code", recorded_at=_RECORDED
    )
    assert isinstance(result, PairwiseJoins)
    return result


def _contour_fixtures(
    project_id: uuid.UUID,
) -> tuple[FragmentChords, FragmentChords, FragmentChords]:
    left_polygon: Polygon = (
        (0.0, 0.0),
        (2.0, 0.0),
        (2.0, 1.0),
        (2.0, 2.0),
        (0.0, 2.0),
    )
    matching_polygon: Polygon = left_polygon
    other_polygon: Polygon = (
        (0.0, 0.0),
        (2.0, 0.0),
        (3.0, 1.0),
        (2.0, 2.0),
        (0.0, 2.0),
    )
    chord: Chord = ((2.0, 0.0), (2.0, 2.0))
    return (
        _pool_fragment(project_id, "left", left_polygon, chord),
        _pool_fragment(project_id, "matching", matching_polygon, chord),
        _pool_fragment(project_id, "other", other_polygon, chord),
    )


def test_multiscale_contour_evidence_distinguishes_a_midpoint() -> None:
    left, matching, other = _contour_fixtures(uuid.uuid4())
    matching_result = _propose((left, matching))
    other_result = _propose((left, other))
    matching_scores = [join.scores[0].value for join in matching_result.joins]
    other_scores = [join.scores[0].value for join in other_result.joins]
    assert max(matching_scores) > max(other_scores)
    assert len(matching_result.joins) == len(other_result.joins) == 2
    blob = json.loads(matching_result.run.provenance.parameter_blob)
    assert blob["contour_evidence"] == "outline_arc_length"
    assert blob["contour_scales"] == [4, 8, 16]
    assert blob["evidence_limitations"] == []
    assert blob["score_uses_rectangle"] is False
    assert blob["score_uses_chord_gap"] is False
    assert blob["candidate_policy"] == "retain_all_candidates"


def test_matrix_warp_or_shrinkage_states_the_rigid_model_limitation() -> None:
    left, _matching, warped = _contour_fixtures(uuid.uuid4())
    result = _propose((left, warped))
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["deformation_model"] == "rigid_only"
    assert blob["warp_shrinkage_limitation"] == "no_validated_deformation_model"
    assert all(join.epistemic_class == "hypothesis" for join in result.joins)
    assert all(join.scores[0].value <= 0.0 for join in result.joins)


def test_matrix_contradictory_joins_stay_competing_and_contest_assemblies() -> None:
    left, matching, other = _contour_fixtures(uuid.uuid4())
    result = _propose((left, matching, other))
    assert len(result.joins) == 6
    assert len({join.id for join in result.joins}) == 6
    assert (
        len(
            {
                frozenset((join.fragment_a_id, join.fragment_b_id))
                for join in result.joins
            }
        )
        == 3
    )
    assert all(join.epistemic_class == "hypothesis" for join in result.joins)
    assert all(event.status == "proposed" for event in result.proposed)

    contested_join = result.joins[0]
    assembly = AssemblyContent.create(
        page_frame_id=uuid.uuid4(),
        producer="human",
        join_ids=(contested_join.id,),
    )
    stream = StatusStream()
    for target_id in (contested_join.id, assembly.id):
        stream.append(
            target_id=target_id,
            status="proposed",
            recorded_at=_RECORDED,
            actor="matrix",
        )
    validation = ValidationLog.create(
        joins=result.joins,
        assemblies=(assembly,),
        status_events=stream.events,
    )
    validation.decide(
        contested_join.id,
        "reject",
        actor="reviewer",
        decided_at="2020-01-01T00:00:01Z",
    )
    assert validation.current_status(assembly.id) == "contested"
    assert (
        validation.current_status(contested_join.id)
        == "rejected-via-ValidationDecision"
    )
    assert len(result.joins) == 6
