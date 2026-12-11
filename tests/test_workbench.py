"""Display-side pool loading for the workbench, without a display."""

import math
from pathlib import Path

import pytest

from prw.fixture_tiff import write_fixture_tiff
from prw.lossless_tiff import DecodedRaster, read_lossless_tiff
from prw.review import PoolImage, RankRequest, ReviewFailure, ReviewSession
from prw.synthetic_tear import generate_synthetic_leaf
from prw.workbench import (
    Cell,
    PoolRaster,
    Pose,
    WorkbenchLoad,
    derive_pose,
    load_workbench_pool,
    nice_scale_length,
    pixel_to_rank_translation,
    pool_cells,
    rank_point_of_pixel,
    scale_bar_text,
    world_extent,
)

_RECORDED = "2026-11-09T00:00:00Z"


def _fragments(tmp_path: Path) -> tuple[Path, tuple[Path, ...]]:
    benchmarks = tmp_path / "benchmarks"
    images = tmp_path / "images"
    generate_synthetic_leaf(
        benchmarks,
        images_dir=images,
        missing_fragment_percentage=0,
        edge_erosion=0,
        rotation=0,
        lighting_variation=0,
        random_seed=3,
        code_version="test-code",
    )
    found = tuple(sorted(images.glob("fragment-*.tif")))
    assert len(found) >= 3
    return benchmarks, found


def _request(
    paths: tuple[Path, ...] | list[Path],
    labels: tuple[str, ...],
    *,
    pixels_per_mm: float | None = 10.0,
    uncertainty: float | None = 0.1,
) -> RankRequest:
    return RankRequest(
        images=tuple(
            PoolImage(label=label, path=path)
            for label, path in zip(labels, paths, strict=True)
        ),
        foreground_threshold=1,
        pixels_per_mm=pixels_per_mm,
        uncertainty=uncertainty,
        minimum_edge_length_mm=0,
        code_version="test-code",
        recorded_at=_RECORDED,
    )


def test_calibrated_load_ranks_and_decodes_pixels(tmp_path: Path) -> None:
    _benchmarks, found = _fragments(tmp_path)
    load = load_workbench_pool(_request((found[0], found[2]), ("piece-a", "piece-b")))
    assert isinstance(load.outcome, ReviewSession)
    assert load.frame == "fragment_local_mm"
    assert load.unit == "mm"
    assert load.pixels_per_mm == 10.0
    assert len(load.rasters) == 2
    assert len(load.pixel_outlines) == 2
    assert [cell.label for cell in load.cells] == ["piece-a", "piece-b"]
    for raster in load.rasters:
        decoded = read_lossless_tiff(raster.path.read_bytes())
        assert isinstance(decoded, DecodedRaster)
        assert raster.width == decoded.width
        assert raster.height == decoded.height
        assert raster.samples == decoded.samples
        assert raster.source_hash.startswith("sha256:")
        assert len(raster.source_hash) == len("sha256:") + 64
        assert raster.decoder_name == decoded.decoder_name
        assert raster.decoder_version == decoded.decoder_version


def test_pixel_rank_stays_in_source_pixels(tmp_path: Path) -> None:
    _benchmarks, found = _fragments(tmp_path)
    load = load_workbench_pool(
        _request(
            (found[0], found[2]),
            ("piece-a", "piece-b"),
            pixels_per_mm=None,
            uncertainty=None,
        )
    )
    assert isinstance(load.outcome, ReviewSession)
    assert load.frame == "source_pixels"
    assert load.unit == "px"
    assert load.pixels_per_mm is None
    # An uncalibrated rank already stores source-pixel polygons, so the
    # pixel outlines are exactly the session fragments' polygons.
    session = load.outcome
    assert isinstance(session, ReviewSession)
    by_label = {item.label: item for item in session.fragments()}
    for outline in load.pixel_outlines:
        assert outline.polygon == by_label[outline.label].polygon


def test_calibrated_pixel_outlines_reproduce_the_session_polygons(
    tmp_path: Path,
) -> None:
    _benchmarks, found = _fragments(tmp_path)
    request = _request((found[0], found[2]), ("piece-a", "piece-b"))
    load = load_workbench_pool(request)
    assert isinstance(load.outcome, ReviewSession)
    session = load.outcome
    fragments = {item.label: item for item in session.fragments()}
    assert request.pixels_per_mm is not None
    for outline in load.pixel_outlines:
        translation = pixel_to_rank_translation(outline.polygon, request.pixels_per_mm)
        mapped = tuple(
            rank_point_of_pixel(x, y, translation, request.pixels_per_mm)
            for x, y in outline.polygon
        )
        reference = fragments[outline.label].polygon
        for got, want in zip(mapped, reference, strict=True):
            assert got == pytest.approx(want, abs=1e-9)


def test_failed_rank_keeps_pixels_and_no_rank_frame(tmp_path: Path) -> None:
    benchmarks, _found = _fragments(tmp_path)
    label_file = benchmarks / "join-label.json"
    label_file.write_text('{"kind": "join"}', encoding="utf-8")
    with pytest.raises(ValueError, match="BenchmarkLabel"):
        load_workbench_pool(_request((label_file,), ("piece-a",)))
    # A flat image with a threshold above every sample fails segmentation:
    # the rank returns a structured failure, the pixels still decode, and
    # the canvas falls back to source pixels because no rank frame exists.
    flat = tmp_path / "flat.tif"
    flat.write_bytes(write_fixture_tiff(4, 4, b"\x80" * 16))
    request = RankRequest(
        images=(PoolImage(label="flat", path=flat),),
        foreground_threshold=255,
        pixels_per_mm=None,
        uncertainty=None,
        minimum_edge_length_mm=0,
        code_version="test-code",
        recorded_at=_RECORDED,
    )
    load = load_workbench_pool(request)
    assert isinstance(load.outcome, ReviewFailure)
    assert load.outcome.record == "FailedSegmentation"
    assert load.frame == "source_pixels"
    assert load.unit == "px"
    assert load.pixel_outlines == ()
    assert len(load.rasters) == 1
    assert load.rasters[0].samples == b"\x80" * 16


def test_missing_path_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a fixture image"):
        load_workbench_pool(_request((tmp_path / "absent.tif",), ("piece-a",)))


def test_cells_do_not_overlap_and_cover_the_pool(tmp_path: Path) -> None:
    # Seed 4 writes three distinct fragments; seed 3 repeats two rasters
    # and the ranker refuses the duplicate chord id.
    images = tmp_path / "images"
    generate_synthetic_leaf(
        tmp_path / "benchmarks",
        images_dir=images,
        missing_fragment_percentage=0,
        edge_erosion=0,
        rotation=0,
        lighting_variation=0,
        random_seed=4,
        code_version="test-code",
    )
    found = tuple(sorted(images.glob("fragment-*.tif")))
    assert len(found) >= 3
    load = load_workbench_pool(
        _request((found[0], found[2], found[1]), ("a", "b", "c"))
    )
    cells = load.cells
    assert len(cells) == 3
    occupied: list[tuple[float, float, float, float]] = []
    for cell in cells:
        assert cell.width > 0 and cell.height > 0
        for other in occupied:
            overlap_x = min(cell.origin_x + cell.width, other[0] + other[2]) - max(
                cell.origin_x, other[0]
            )
            overlap_y = min(cell.origin_y + cell.height, other[1] + other[3]) - max(
                cell.origin_y, other[1]
            )
            assert overlap_x <= 0 or overlap_y <= 0
        occupied.append((cell.origin_x, cell.origin_y, cell.width, cell.height))
    assert load.cell("b").label == "b"
    with pytest.raises(ValueError, match="No pool cell"):
        load.cell("nope")
    with pytest.raises(ValueError, match="No pool raster"):
        load.raster("nope")
    with pytest.raises(ValueError, match="No pixel outline"):
        load.pixel_outline("nope")


def test_world_extent_uses_the_rank_frame(tmp_path: Path) -> None:
    _benchmarks, found = _fragments(tmp_path)
    load = load_workbench_pool(_request((found[0], found[2]), ("piece-a", "piece-b")))
    raster = load.rasters[0]
    assert world_extent(raster, "source_pixels", None) == (
        float(raster.width),
        float(raster.height),
    )
    assert world_extent(raster, "fragment_local_mm", 10.0) == (
        raster.width / 10.0,
        raster.height / 10.0,
    )
    with pytest.raises(ValueError, match="measured scale"):
        world_extent(raster, "fragment_local_mm", None)


def test_pool_cells_empty_pool() -> None:
    assert pool_cells((), "source_pixels", None) == ()


def test_derive_pose_round_trips_a_rigid_transform() -> None:
    source = ((0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0))
    pose = Pose(
        rotation_radians=math.radians(30),
        translation_x=3.5,
        translation_y=-2.25,
    )
    moved = tuple(pose.apply(point) for point in source)
    recovered = derive_pose(source, moved)
    assert recovered.rotation_radians == pytest.approx(pose.rotation_radians)
    assert recovered.translation_x == pytest.approx(pose.translation_x)
    assert recovered.translation_y == pytest.approx(pose.translation_y)
    for point, target in zip(source, moved, strict=True):
        assert recovered.apply(point) == pytest.approx(target)


def test_derive_pose_refuses_a_non_rigid_pair() -> None:
    source = ((0.0, 0.0), (10.0, 0.0), (10.0, 5.0))
    moved = ((0.0, 0.0), (20.0, 0.0), (20.0, 5.0))
    with pytest.raises(ValueError, match="rigid"):
        derive_pose(source, moved)
    with pytest.raises(ValueError, match="two"):
        derive_pose(((1.0, 1.0),), ((1.0, 1.0),))
    with pytest.raises(ValueError, match="distinct"):
        derive_pose(((1.0, 1.0), (1.0, 1.0)), ((0.0, 0.0), (1.0, 1.0)))


def test_nice_scale_length_chooses_1_2_5_steps() -> None:
    assert nice_scale_length(200.0) == 200.0
    assert nice_scale_length(150.0) == 200.0
    assert nice_scale_length(90.0) == 100.0
    assert nice_scale_length(12.0) == 10.0
    assert nice_scale_length(3.5) == 5.0
    assert nice_scale_length(0.7) == 0.5
    assert nice_scale_length(1.0) == 1.0
    for bad in (0.0, -1.0, math.inf, math.nan):
        with pytest.raises(ValueError, match="positive"):
            nice_scale_length(bad)


def test_scale_bar_text_names_the_unit() -> None:
    assert scale_bar_text(2.0, "mm") == "2 mm"
    assert scale_bar_text(200.0, "px") == "200 px"
    with pytest.raises(ValueError, match="px or mm"):
        scale_bar_text(1.0, "cm")  # type: ignore[arg-type]


def test_pool_raster_requires_a_hash_identifier() -> None:
    with pytest.raises(ValueError, match="sha256:"):
        PoolRaster(
            label="a",
            path=Path("a.tif"),
            width=2,
            height=2,
            samples=b"\x80\x80\x80\x80",
            source_hash="deadbeef",
            decoder_name="lossless_tiff",
            decoder_version="1",
        )
    with pytest.raises(ValueError, match="one byte per pixel"):
        PoolRaster(
            label="a",
            path=Path("a.tif"),
            width=2,
            height=2,
            samples=b"\x80",
            source_hash="sha256:" + "0" * 64,
            decoder_name="lossless_tiff",
            decoder_version="1",
        )


def _rectangle(x0: int, y0: int, x1: int, y1: int) -> set[tuple[int, int]]:
    return {
        (x_coord, y_coord)
        for x_coord in range(x0, x1 + 1)
        for y_coord in range(y0, y1 + 1)
    }


def _mounted_cutting(
    width: int,
    height: int,
    piece: set[tuple[int, int]],
    hole: tuple[int, int],
) -> bytes:
    samples = bytearray([20]) * (width * height)
    for x_coord, y_coord in piece:
        samples[y_coord * width + x_coord] = 180
    samples[hole[1] * width + hole[0]] = 0
    return write_fixture_tiff(width, height, bytes(samples))


def _mounted_request(
    paths: tuple[Path, Path],
    *,
    treatment: str | None,
    pixels_per_mm: float | None,
    uncertainty: float | None,
) -> RankRequest:
    return RankRequest(
        images=(
            PoolImage(label="piece-a", path=paths[0]),
            PoolImage(label="piece-b", path=paths[1]),
        ),
        foreground_threshold=1,
        pixels_per_mm=pixels_per_mm,
        uncertainty=uncertainty,
        minimum_edge_length_mm=0,
        code_version="test-code",
        recorded_at=_RECORDED,
        border_mount_treatment=treatment,
    )


def test_workbench_keeps_the_hole_until_the_mount_treatment_is_named(
    tmp_path: Path,
) -> None:
    paths = (tmp_path / "a.tif", tmp_path / "b.tif")
    paths[0].write_bytes(_mounted_cutting(30, 30, _rectangle(8, 8, 21, 21), (2, 2)))
    paths[1].write_bytes(_mounted_cutting(36, 36, _rectangle(10, 10, 25, 25), (3, 2)))
    untreated = load_workbench_pool(
        _mounted_request(
            paths,
            treatment=None,
            pixels_per_mm=None,
            uncertainty=None,
        )
    )
    assert isinstance(untreated.outcome, ReviewFailure)
    assert untreated.outcome.record == "FailedSegmentation"
    assert untreated.outcome.detail == "hole"
    assert untreated.frame == "source_pixels"
    assert untreated.unit == "px"
    assert untreated.pixel_outlines == ()
    assert len(untreated.rasters) == 2

    treated = load_workbench_pool(
        _mounted_request(
            paths,
            treatment="frame_mode_support",
            pixels_per_mm=None,
            uncertainty=None,
        )
    )
    assert isinstance(treated.outcome, ReviewSession)
    assert treated.frame == "source_pixels"
    assert treated.unit == "px"
    assert treated.pixels_per_mm is None
    assert treated.pixel_outline("piece-a").polygon == (
        (8.0, 8.0),
        (21.0, 8.0),
        (21.0, 21.0),
        (8.0, 21.0),
    )
    assert treated.outcome.rows()
    assert all(row.epistemic_class == "hypothesis" for row in treated.outcome.rows())

    # A measured scale stores millimetre polygons, so the pixel pass runs
    # again. It has to carry the same mount treatment or the hole returns.
    scaled = load_workbench_pool(
        _mounted_request(
            paths,
            treatment="frame_mode_support",
            pixels_per_mm=10.0,
            uncertainty=0.1,
        )
    )
    assert isinstance(scaled.outcome, ReviewSession)
    assert scaled.frame == "fragment_local_mm"
    assert scaled.unit == "mm"
    assert (
        scaled.pixel_outline("piece-a").polygon
        == treated.pixel_outline("piece-a").polygon
    )
    assert scaled.pixel_outline("piece-b").polygon == (
        (10.0, 10.0),
        (25.0, 10.0),
        (25.0, 25.0),
        (10.0, 25.0),
    )


def test_load_exposes_the_session_rows_without_reordering(
    tmp_path: Path,
) -> None:
    _benchmarks, found = _fragments(tmp_path)
    load = load_workbench_pool(_request((found[0], found[2]), ("piece-a", "piece-b")))
    session = load.outcome
    assert isinstance(session, ReviewSession)
    rows = session.rows()
    assert len(rows) == 32
    assert rows[0].rank == 1
    assert all(row.epistemic_class == "hypothesis" for row in rows)
    sketch = session.placement(rows[0].join_id)
    assert sketch.frame == "fragment_local_mm"
    pose = derive_pose(
        {f.label: f for f in session.fragments()}[sketch.moved_label].polygon,
        sketch.moved_polygon,
    )
    assert isinstance(pose, Pose)
    assert isinstance(load, WorkbenchLoad)
    assert isinstance(load.cells[0], Cell)
