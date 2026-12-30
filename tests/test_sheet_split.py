"""Unit tests for ``prw.sheet_split`` (algorithm sheet_split version 1).

All fixtures are synthetic rasters wrapped in the fixture TIFF layout or
PNG bytes. No read of ``data/``, ``scans/``, ``real_data/``, or model
weights. Every result is a synthetic-fixture result.
"""

from __future__ import annotations

import json
import uuid

import numpy as np
import pytest
from PIL import Image

from prw.identity import hash_value
from prw.ingest import IntegrityFailure
from prw.sheet_split import (
    ALGORITHM_NAME,
    ALGORITHM_VERSION,
    FailedSheetSplit,
    SheetSplit,
    SheetSplitInputFailure,
    split_project_id,
    split_sheet,
    write_fragment_crops,
)
from prw.synthetic_tear import _uncompressed_grayscale_tiff

_RECORDED = "2026-12-30T00:00:00Z"
_BOXES = (
    (20, 20, 120, 100),
    (160, 20, 260, 100),
    (300, 20, 400, 100),
    (20, 150, 120, 230),
    (160, 150, 260, 230),
    (300, 150, 400, 230),
)


def _sheet_array(*, dark: bool) -> np.ndarray:
    """Six pieces on one 600x400 canvas, plus one sub-minimum speck."""
    array = np.full((400, 600), 235 if dark else 0, dtype=np.uint8)
    for index, (x0, y0, x1, y1) in enumerate(_BOXES):
        value = 40 + index * 10 if dark else 215 - index * 10
        array[y0:y1, x0:x1] = value
    speck = 30 if dark else 225
    array[300:305, 300:305] = speck
    return array


def _payload(array: np.ndarray) -> bytes:
    height, width = array.shape
    return _uncompressed_grayscale_tiff(width, height, array.tobytes())


def _split(payload: bytes, **overrides: object) -> object:
    options: dict[str, object] = {
        "label_prefix": "sheet",
        "foreground_threshold": 128,
        "foreground": "dark",
        "min_component_area_px": 100,
        "code_version": "test-code",
        "recorded_at": _RECORDED,
    }
    options.update(overrides)
    return split_sheet(payload, **options)  # type: ignore[arg-type]


def test_six_piece_dark_sheet_splits_into_six_outlines() -> None:
    result = _split(_payload(_sheet_array(dark=True)))
    assert isinstance(result, SheetSplit)
    assert result.run.status == "completed"
    assert result.run.attempt_id is None
    assert result.run.provenance.algorithm_name == ALGORITHM_NAME == "sheet_split"
    assert result.run.provenance.algorithm_version == ALGORITHM_VERSION == "1"
    assert result.frame.kind == "source_pixels"
    assert len(result.fragments) == 6
    assert result.component_count == 7
    assert result.excluded_below_min_area == 1
    assert result.excluded_degenerate == 0
    for index, item in enumerate(result.fragments):
        assert item.label == f"sheet-{index + 1:04d}"
        assert item.outline.epistemic_class == "interpretation"
        assert item.outline.producer == "machine"
        assert item.outline.run_id == result.run.id
        assert item.outline.frame_id == result.frame.id
        assert item.proposed.status == "proposed"
        assert item.proposed.target_id == item.outline.id
        assert len(item.outline.polygon) == 4
        x0, y0, x1, y1 = _BOXES[index]
        assert item.bounds_px == (x0, y0, x1 - 1, y1 - 1)
        assert item.area_px == (x1 - x0) * (y1 - y0)
        assert item.touches_frame is False


def test_light_polarity_on_the_inverted_sheet_gives_the_same_polygons() -> None:
    dark = _split(_payload(_sheet_array(dark=True)))
    light = _split(
        _payload(255 - _sheet_array(dark=True)),
        foreground="light",
    )
    assert isinstance(dark, SheetSplit)
    assert isinstance(light, SheetSplit)
    assert [item.outline.polygon for item in light.fragments] == [
        item.outline.polygon for item in dark.fragments
    ]
    assert light.run.provenance.parameter_blob != dark.run.provenance.parameter_blob


def test_wrong_polarity_splits_the_background_instead() -> None:
    """Polarity is explicit: light foreground on a dark-piece sheet keeps
    the light background as one giant component, and an all-dark raster
    under light polarity keeps nothing."""
    background_split = _split(_payload(_sheet_array(dark=True)), foreground="light")
    assert isinstance(background_split, SheetSplit)
    assert len(background_split.fragments) == 1
    assert background_split.fragments[0].area_px > 100_000
    assert background_split.fragments[0].touches_frame is True
    empty = np.full((50, 50), 40, dtype=np.uint8)
    result = _split(_payload(empty), foreground="light")
    assert isinstance(result, FailedSheetSplit)
    assert result.kind == "no_components"
    assert result.run.status == "failed"
    assert result.run.attempt_id is not None


def test_min_area_excludes_and_counts_small_components() -> None:
    small = _split(_payload(_sheet_array(dark=True)), min_component_area_px=100)
    assert isinstance(small, SheetSplit)
    assert len(small.fragments) == 6
    assert small.excluded_below_min_area == 1
    big = _split(_payload(_sheet_array(dark=True)), min_component_area_px=8_001)
    assert isinstance(big, FailedSheetSplit)
    assert big.kind == "no_components"


def test_degenerate_contour_is_excluded_and_counted() -> None:
    array = np.full((60, 300), 235, dtype=np.uint8)
    array[10, 20:280] = 40
    array[30:50, 40:80] = 40
    result = _split(_payload(array), min_component_area_px=100)
    assert isinstance(result, SheetSplit)
    assert len(result.fragments) == 1
    assert result.excluded_degenerate == 1
    assert result.fragments[0].label == "sheet-0001"
    assert result.fragments[0].bounds_px == (40, 30, 79, 49)


def test_enclosed_background_is_counted_and_does_not_fail_the_split() -> None:
    array = _sheet_array(dark=True)
    array[60:70, 60:70] = 235
    result = _split(_payload(array))
    assert isinstance(result, SheetSplit)
    assert len(result.fragments) == 6
    assert result.enclosed_background_regions == 1


def test_frame_touching_component_is_kept_and_flagged() -> None:
    array = np.full((100, 100), 235, dtype=np.uint8)
    array[0:40, 0:40] = 40
    result = _split(_payload(array))
    assert isinstance(result, SheetSplit)
    assert len(result.fragments) == 1
    assert result.fragments[0].touches_frame is True


def test_split_is_deterministic_and_derives_project_id_from_the_source() -> None:
    payload = _payload(_sheet_array(dark=True))
    first = _split(payload)
    second = _split(payload)
    assert isinstance(first, SheetSplit)
    assert isinstance(second, SheetSplit)
    assert first.run.id == second.run.id
    assert [item.outline.id for item in first.fragments] == [
        item.outline.id for item in second.fragments
    ]
    expected_project = split_project_id(first.content_hash)
    assert all(item.fragment.project_id == expected_project for item in first.fragments)
    assert first.fragments[0].fragment.identification_status == "detected"


def test_parameter_blob_records_the_full_split_contract() -> None:
    result = _split(_payload(_sheet_array(dark=True)))
    assert isinstance(result, SheetSplit)
    blob = json.loads(result.run.provenance.parameter_blob)
    assert blob["foreground"] == "dark"
    assert blob["foreground_threshold"] == 128
    assert blob["min_component_area_px"] == 100
    assert blob["connectivity"] == 4
    assert blob["component_count"] == 7
    assert blob["kept_component_count"] == 6
    assert blob["excluded_below_min_area"] == 1
    assert blob["excluded_degenerate"] == 0
    assert blob["enclosed_background_regions"] == 0
    assert blob["opencv_version"]
    assert [item["label"] for item in blob["components"]] == [
        f"sheet-{index + 1:04d}" for index in range(6)
    ]
    envelope = result.run.provenance
    assert envelope.source_hashes == (result.content_hash,)
    assert envelope.model_hash == "absent"
    assert envelope.random_seed is None
    assert envelope.decoder_name == "synthetic_uncompressed_tiff"
    assert envelope.decoder_version == "1"
    assert envelope.code_version == "test-code"


def test_png_input_uses_the_pillow_decoder() -> None:
    import io

    array = _sheet_array(dark=False)
    buffer = io.BytesIO()
    Image.fromarray(array, "L").save(buffer, "PNG")
    result = _split(buffer.getvalue(), foreground="light", foreground_threshold=128)
    assert isinstance(result, SheetSplit)
    assert len(result.fragments) == 6
    assert result.run.provenance.decoder_name == "pillow"
    assert result.media_type == "image/png"


def test_unsupported_media_type_is_a_staged_input_failure() -> None:
    result = _split(b"GIF89a" + b"\x00" * 32)
    assert isinstance(result, SheetSplitInputFailure)
    assert result.stage == "ingest"
    assert result.kind == "unsupported_media_type"
    assert result.provenance.algorithm_name == "sheet_split"
    assert result.provenance.decoder_name == "absent"


def test_corrupt_png_is_a_staged_decode_failure() -> None:
    result = _split(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, foreground="light")
    assert isinstance(result, SheetSplitInputFailure)
    assert result.stage == "decode"
    assert result.kind == "corrupt"
    assert result.provenance.decoder_name == "pillow"


def test_checksum_mismatch_returns_an_integrity_failure() -> None:
    payload = _payload(_sheet_array(dark=True))
    wrong = hash_value(b"different bytes")
    result = _split(payload, expected_hash=wrong)
    assert isinstance(result, IntegrityFailure)
    assert result.presented_hash == hash_value(payload)
    assert result.expected_hash == wrong


def test_explicit_project_id_is_stored_on_every_fragment() -> None:
    project_id = uuid.uuid4()
    result = _split(_payload(_sheet_array(dark=True)), project_id=project_id)
    assert isinstance(result, SheetSplit)
    assert all(item.fragment.project_id == project_id for item in result.fragments)


def test_invalid_parameters_are_refused() -> None:
    payload = _payload(_sheet_array(dark=True))
    with pytest.raises(ValueError, match="foreground_threshold"):
        _split(payload, foreground_threshold=300)
    with pytest.raises(ValueError, match="foreground is dark or light"):
        _split(payload, foreground="sideways")
    with pytest.raises(ValueError, match="min_component_area_px"):
        _split(payload, min_component_area_px=0)
    with pytest.raises(ValueError, match="label_prefix"):
        _split(payload, label_prefix="")


def test_write_fragment_crops_writes_pngs_and_a_manifest(tmp_path) -> None:  # type: ignore[no-untyped-def]
    result = _split(_payload(_sheet_array(dark=True)))
    assert isinstance(result, SheetSplit)
    out_dir = tmp_path / "crops"
    manifest = write_fragment_crops(result, out_dir)
    assert manifest["record"] == "sheet_split_manifest"
    assert manifest["fragment_count"] == 6
    assert manifest["crops_normalized_to_bright_foreground"] is True
    assert manifest["suggested_rank_foreground_threshold"] == 128
    assert manifest["source_hash"] == result.content_hash
    assert manifest["run_id"] == str(result.run.id)
    files = sorted(path.name for path in out_dir.iterdir())
    assert files == ["manifest.json"] + [f"sheet-{i:04d}.png" for i in range(1, 7)]
    crop = np.asarray(Image.open(out_dir / "sheet-0001.png"))
    assert crop.shape == (80, 100)
    assert crop.min() == 215
    stored = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert stored["fragments"][0]["label"] == "sheet-0001"
    with pytest.raises(ValueError, match="cannot create new file"):
        write_fragment_crops(result, out_dir)


def test_write_fragment_crops_keeps_light_polarity_unnormalized(tmp_path) -> None:  # type: ignore[no-untyped-def]
    result = _split(
        _payload(_sheet_array(dark=False)),
        foreground="light",
    )
    assert isinstance(result, SheetSplit)
    out_dir = tmp_path / "crops"
    manifest = write_fragment_crops(result, out_dir)
    assert manifest["crops_normalized_to_bright_foreground"] is False
    assert manifest["suggested_rank_foreground_threshold"] == 128
    crop = np.asarray(Image.open(out_dir / "sheet-0001.png"))
    assert crop.max() == 215
