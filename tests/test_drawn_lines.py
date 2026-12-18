"""Hand-drawn lines are interpretations in fragment_local_mm.

The recognizer is the existing line reader with a stub predictor. No weight
file is downloaded. The source image is a synthetic fixture.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from prw.drawn_lines import commit_line_records, hand_drawn_line
from prw.fixture_tiff import write_fixture_tiff
from prw.htr_lines import LineHtrBatch, LineHtrRequest, recognize_lines
from prw.reading_log import load_reading_rows
from prw.review import LOCAL_OPERATOR, PoolImage, RankRequest, ReviewSession
from prw.segment import pool_project_id
from prw.store import init_project
from prw.workbench import (
    load_workbench_pool,
    pixel_to_rank_translation,
    rank_point_of_pixel,
)

_RECORDED = "2026-11-09T00:00:00Z"


def _image() -> bytes:
    width = 12
    height = 8
    samples = bytearray(width * height)
    for y_coord in range(1, 7):
        for x_coord in range(1, 11):
            samples[y_coord * width + x_coord] = 255
    return write_fixture_tiff(width, height, bytes(samples))


def _load(tmp_path: Path):
    path = tmp_path / "fragment.tif"
    path.write_bytes(_image())
    return load_workbench_pool(
        RankRequest(
            images=(PoolImage(label="shelf-4", path=path),),
            foreground_threshold=1,
            pixels_per_mm=4.0,
            uncertainty=0.2,
            minimum_edge_length_mm=0,
            code_version="test-code",
            recorded_at=_RECORDED,
        )
    )


def test_a_drawn_baseline_is_stored_in_fragment_local_mm(tmp_path: Path) -> None:
    load = _load(tmp_path)
    assert isinstance(load.outcome, ReviewSession)
    assert load.frame == "fragment_local_mm"
    assert load.pixels_per_mm == 4.0
    outline = load.pixel_outline("shelf-4")
    translation = pixel_to_rank_translation(outline.polygon, 4.0)
    baseline_mm = (
        rank_point_of_pixel(2.0, 3.0, translation, 4.0),
        rank_point_of_pixel(6.0, 3.0, translation, 4.0),
    )
    drawn = hand_drawn_line(
        label="shelf-4",
        fragment_id=outline.fragment_id,
        baseline_mm=baseline_mm,
        half_height_mm=0.25,
        translation=translation,
        pixels_per_mm=4.0,
    )
    assert drawn.baseline_px == ((2.0, 3.0), (6.0, 3.0))
    assert drawn.region_px[0][1] == 2.0 or drawn.region_px[0][1] == 4.0
    weights = tmp_path / "medium.safetensors"
    weights.write_bytes(b"weights-for-the-test")
    result = recognize_lines(
        LineHtrRequest(
            presented=_image(),
            label="shelf-4",
            lines=(drawn.supplied(),),
            foreground_threshold=1,
            pixels_per_mm=4.0,
            uncertainty=0.2,
            operator_id=LOCAL_OPERATOR,
            session_id="session-1",
            weight_bytes=weights.read_bytes(),
            model_path=weights,
            code_version="test-code",
            runtime_version="7.1.1",
            recorded_at=_RECORDED,
            derivative_dir=tmp_path / "derivatives",
            project_id=pool_project_id("shelf-4"),
        ),
        lambda _presented, _path: "\u03b1",
    )
    assert isinstance(result, LineHtrBatch)
    stored = result.lines[0]
    assert stored.epistemic_class == "interpretation"
    assert stored.producer == "human"
    assert stored.run_id is None
    assert stored.operator_id == LOCAL_OPERATOR
    assert stored.frame_id == result.frame.id
    assert result.frame.kind == "fragment_local_mm"
    for drawn_point, stored_point in zip(baseline_mm, stored.baseline, strict=True):
        assert stored_point == drawn_point
    reading = result.readings[0]
    assert reading.reading.epistemic_class == "interpretation"
    assert reading.reading.producer == "machine"
    assert reading.reading.text_line_id == stored.id
    assert all(item.text_status == "ocr_inferred" for item in reading.graphemes)
    home = tmp_path / "home"
    home.mkdir()
    (home / "AppData" / "Local").mkdir(parents=True)
    store = init_project(tmp_path / "project", home=home, env={}, platform="linux")
    commit_line_records(store, result.records())
    row = store.fetch("text_line_hypothesis", str(stored.id))
    assert row is not None
    assert row["epistemic_class"] == "interpretation"
    assert row["producer"] == "human"
    assert row["operator_id"] == LOCAL_OPERATOR
    assert "run_id" not in row
    listed = load_reading_rows(store, stored.fragment_id)
    assert len(listed) == 1
    assert listed[0].epistemic_class == "interpretation"
    assert listed[0].producer == "machine"
    assert listed[0].text_statuses == ("ocr_inferred",)
    assert listed[0].text_line_id == stored.id
    again = store.fetch("text_line_hypothesis", str(stored.id))
    commit_line_records(store, result.records())
    assert store.fetch("text_line_hypothesis", str(stored.id)) == again
    assert uuid.UUID(str(row["fragment_id"])) == outline.fragment_id
