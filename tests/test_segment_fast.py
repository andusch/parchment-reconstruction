"""Equivalence and performance of the vectorized large-raster segmenter.

``prw.segment`` dispatches rasters above ``FAST_PATH_MIN_PIXELS`` to
``prw.segment_fast``. The fast path must be byte-identical to the pure
path: same masks, regions, polygons, failure kinds, analysis details,
parameter blobs, and run ids. These tests prove that on a battery of
synthetic masks, with and without each treatment, and they pin the
dispatch bound and the large-raster runtime. All fixtures are synthetic;
no read of ``data/``, ``scans/``, ``real_data/``, or model weights.
"""

from __future__ import annotations

import time
import uuid

import numpy as np
import pytest

import prw.segment as segment
import prw.segment_fast as segment_fast
from prw.identity import canonical_json
from prw.segment import (
    FILL_WITHOUT_4_INTERIOR,
    FRAME_MODE_SUPPORT,
    NOT_ABOVE_FRAME_SPLIT,
    FailedSegmentation,
    SegmentationLog,
    SegmentedOutline,
)
from prw.synthetic_tear import _uncompressed_grayscale_tiff

_RECORDED = "2020-01-01T00:00:00Z"

_TREATMENTS = (None, FILL_WITHOUT_4_INTERIOR)
_MOUNTS = (None, NOT_ABOVE_FRAME_SPLIT, FRAME_MODE_SUPPORT)


def _pure(
    samples: bytes,
    width: int,
    height: int,
    threshold: int,
    treatment: str | None,
    mount: str | None,
) -> tuple[object, str, object, bytes]:
    """Run the pure pipeline and return kind, details JSON, corners, mask."""
    raw_mask = segment._mask(samples, threshold)
    prepared_mask = segment._prepared_mask(
        samples, width, height, threshold, treatment, mount
    )
    changed = raw_mask != prepared_mask
    raw_analysis = segment._analyse_mask(raw_mask, width, height)
    prepared_analysis = (
        segment._analyse_mask(prepared_mask, width, height) if changed else raw_analysis
    )
    kind = segment._failure_kind_from_analysis(prepared_analysis)
    details = segment._combined_details(
        prepared_analysis,
        raw_analysis,
        width,
        height,
        kind,
        treatment_changed=changed,
    )
    corners = prepared_analysis.outlines[0] if kind is None else None
    return kind, canonical_json(details), corners, bytes(prepared_mask)


def _cases() -> list[tuple[bytes, int, int, int, str | None, str | None]]:
    """Synthetic masks: random fields plus structured edge cases."""
    rng = np.random.default_rng(20261230)
    cases: list[tuple[bytes, int, int, int, str | None, str | None]] = []
    for trial in range(120):
        height = int(rng.integers(3, 45))
        width = int(rng.integers(3, 45))
        density = float(rng.uniform(0.05, 0.95))
        field = (rng.random((height, width)) < density).astype(np.uint8)
        field = field * int(rng.integers(50, 255))
        cases.append(
            (
                field.tobytes(),
                width,
                height,
                int(rng.integers(1, 200)),
                _TREATMENTS[trial % 2],
                _MOUNTS[trial % 3],
            )
        )

    def rect(
        width: int,
        height: int,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        value: int = 230,
        background: int = 0,
    ) -> np.ndarray:
        array = np.full((height, width), background, dtype=np.uint8)
        array[y0 : y1 + 1, x0 : x1 + 1] = value
        return array

    structured: list[tuple[np.ndarray, int, str | None, str | None]] = [
        (rect(20, 20, 5, 5, 14, 14), 100, None, None),
        (rect(20, 20, 5, 5, 14, 14), 100, None, NOT_ABOVE_FRAME_SPLIT),
        (rect(20, 20, 5, 5, 14, 14), 100, None, FRAME_MODE_SUPPORT),
        (rect(20, 20, 0, 0, 10, 10), 100, None, None),
        (rect(20, 20, 19, 19, 19, 19), 100, None, None),
        (np.zeros((10, 10), dtype=np.uint8), 100, None, None),
        (np.full((10, 10), 200, dtype=np.uint8), 100, None, None),
    ]
    holed = rect(20, 20, 3, 3, 16, 16)
    holed[9, 9] = 0
    structured.append((holed, 100, None, None))
    structured.append((holed, 100, FILL_WITHOUT_4_INTERIOR, None))
    deep_hole = rect(20, 20, 3, 3, 16, 16)
    deep_hole[8:11, 8:11] = 0
    structured.append((deep_hole, 100, None, None))
    structured.append((deep_hole, 100, FILL_WITHOUT_4_INTERIOR, None))
    two = rect(30, 20, 2, 2, 8, 8)
    two[12:18, 20:28] = 230
    structured.append((two, 100, None, None))
    mounted = np.full((30, 30), 40, dtype=np.uint8)
    mounted[8:22, 8:22] = 230
    mounted[0:30, 0:3] = 20
    mounted[0:3, 0:30] = 20
    structured.append((mounted, 100, None, NOT_ABOVE_FRAME_SPLIT))
    structured.append((mounted, 100, None, FRAME_MODE_SUPPORT))
    structured.append((mounted, 100, FILL_WITHOUT_4_INTERIOR, FRAME_MODE_SUPPORT))
    structured.append((mounted, 100, FILL_WITHOUT_4_INTERIOR, NOT_ABOVE_FRAME_SPLIT))
    for array, threshold, treatment, mount in structured:
        height, width = array.shape
        cases.append((array.tobytes(), width, height, threshold, treatment, mount))
    # Tiny rasters, extreme thresholds, and uniform fields under every
    # treatment, the cases a size-dispatched path could otherwise miss.
    for width, height in ((1, 1), (1, 5), (5, 1), (2, 2), (2, 3)):
        for fill in (0, 255):
            array = np.full((height, width), fill, dtype=np.uint8)
            cases.append((array.tobytes(), width, height, 128, None, None))
    extremes = np.full((7, 9), 200, dtype=np.uint8)
    extremes[3, 4] = 0
    for threshold in (0, 255):
        for mount in _MOUNTS:
            cases.append((extremes.tobytes(), 9, 7, threshold, None, mount))
    for fill in (0, 255):
        array = np.full((9, 7), fill, dtype=np.uint8)
        for mount in _MOUNTS:
            for treatment in _TREATMENTS:
                cases.append((array.tobytes(), 7, 9, 128, treatment, mount))
    return cases


@pytest.mark.parametrize(
    "samples,width,height,threshold,treatment,mount",
    _cases(),
    ids=lambda value: str(value)[:24] if isinstance(value, int) else "",
)
def test_fast_path_is_byte_identical_to_the_pure_path(
    samples: bytes,
    width: int,
    height: int,
    threshold: int,
    treatment: str | None,
    mount: str | None,
) -> None:
    pure_kind, pure_details, pure_corners, pure_mask = _pure(
        samples, width, height, threshold, treatment, mount
    )
    _raw, prepared, _changed = segment_fast._prepared_masks(
        samples, width, height, threshold, treatment, mount
    )
    assert prepared.tobytes() == pure_mask
    fast_kind, fast_details, fast_corners = segment_fast.analyse_large(
        samples, width, height, threshold, treatment, mount
    )
    assert fast_kind == pure_kind
    assert canonical_json(fast_details) == pure_details
    assert fast_corners == pure_corners


def _segment_with_dispatch(
    payload: bytes,
    *,
    threshold: int,
    treatment: str | None = None,
    mount: str | None = None,
    fast_path_min_pixels: int,
    monkeypatch: pytest.MonkeyPatch,
) -> object:
    monkeypatch.setattr(segment, "FAST_PATH_MIN_PIXELS", fast_path_min_pixels)
    return SegmentationLog().segment(
        payload,
        project_id=uuid.uuid4(),
        label="shelf-4",
        foreground_threshold=threshold,
        code_version="test-code",
        recorded_at=_RECORDED,
        enclosed_background_treatment=treatment,
        border_mount_treatment=mount,
    )


@pytest.mark.parametrize("treatment", _TREATMENTS)
@pytest.mark.parametrize("mount", _MOUNTS)
def test_forced_paths_produce_the_same_run_and_outline(
    treatment: str | None,
    mount: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same input takes the same run id on either path."""
    rng = np.random.default_rng(77)
    height, width = 60, 70
    field = (rng.random((height, width)) < 0.4).astype(np.uint8) * 220
    field[10:50, 10:60] = 230
    payload = _uncompressed_grayscale_tiff(width, height, field.tobytes())
    pure = _segment_with_dispatch(
        payload,
        threshold=100,
        treatment=treatment,
        mount=mount,
        fast_path_min_pixels=10**18,
        monkeypatch=monkeypatch,
    )
    fast = _segment_with_dispatch(
        payload,
        threshold=100,
        treatment=treatment,
        mount=mount,
        fast_path_min_pixels=0,
        monkeypatch=monkeypatch,
    )
    assert type(pure) is type(fast)
    if isinstance(pure, SegmentedOutline):
        assert isinstance(fast, SegmentedOutline)
        assert fast.run.id == pure.run.id
        assert fast.outline.id == pure.outline.id
        assert fast.outline.polygon == pure.outline.polygon
        assert fast.run.provenance.parameter_blob == pure.run.provenance.parameter_blob
        return
    assert isinstance(pure, FailedSegmentation)
    assert isinstance(fast, FailedSegmentation)
    assert fast.kind == pure.kind
    assert fast.run.provenance.parameter_blob == pure.run.provenance.parameter_blob


def test_dispatch_bound_routes_small_and_large_rasters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[int, int]] = []
    real_analyse_large = segment_fast.analyse_large

    def spy(
        samples: bytes,
        width: int,
        height: int,
        threshold: int,
        treatment: str | None,
        mount: str | None,
    ) -> object:
        calls.append((width, height))
        return real_analyse_large(samples, width, height, threshold, treatment, mount)

    monkeypatch.setattr(segment, "analyse_large", spy)
    small = np.zeros((64, 64), dtype=np.uint8)
    small[8:56, 8:56] = 230
    small_payload = _uncompressed_grayscale_tiff(64, 64, small.tobytes())
    result = _segment_with_dispatch(
        small_payload,
        threshold=100,
        fast_path_min_pixels=segment.FAST_PATH_MIN_PIXELS,
        monkeypatch=monkeypatch,
    )
    assert isinstance(result, SegmentedOutline)
    assert calls == []
    large = np.zeros((600, 600), dtype=np.uint8)
    large[40:560, 40:560] = 230
    large_payload = _uncompressed_grayscale_tiff(600, 600, large.tobytes())
    result = _segment_with_dispatch(
        large_payload,
        threshold=100,
        fast_path_min_pixels=segment.FAST_PATH_MIN_PIXELS,
        monkeypatch=monkeypatch,
    )
    assert isinstance(result, SegmentedOutline)
    assert calls == [(600, 600)]


def test_dispatch_bound_is_exact(monkeypatch: pytest.MonkeyPatch) -> None:
    """512x512 is exactly the bound (pure); 513x512 is above it (fast)."""
    calls: list[tuple[int, int]] = []
    real_analyse_large = segment_fast.analyse_large

    def spy(
        samples: bytes,
        width: int,
        height: int,
        threshold: int,
        treatment: str | None,
        mount: str | None,
    ) -> object:
        calls.append((width, height))
        return real_analyse_large(samples, width, height, threshold, treatment, mount)

    monkeypatch.setattr(segment, "analyse_large", spy)
    at_bound = np.zeros((512, 512), dtype=np.uint8)
    at_bound[64:448, 64:448] = 230
    payload = _uncompressed_grayscale_tiff(512, 512, at_bound.tobytes())
    result = _segment_with_dispatch(
        payload,
        threshold=100,
        fast_path_min_pixels=segment.FAST_PATH_MIN_PIXELS,
        monkeypatch=monkeypatch,
    )
    assert isinstance(result, SegmentedOutline)
    assert calls == []
    above = np.zeros((512, 513), dtype=np.uint8)
    above[64:448, 64:448] = 230
    payload = _uncompressed_grayscale_tiff(513, 512, above.tobytes())
    result = _segment_with_dispatch(
        payload,
        threshold=100,
        fast_path_min_pixels=segment.FAST_PATH_MIN_PIXELS,
        monkeypatch=monkeypatch,
    )
    assert isinstance(result, SegmentedOutline)
    assert calls == [(513, 512)]


def test_large_raster_segments_well_under_five_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 1600x1600 raster finishes far inside the five-second bound."""
    height = width = 1600
    yy, xx = np.mgrid[0:height, 0:width]
    field = np.zeros((height, width), dtype=np.uint8)
    field[((xx - 800) ** 2 + (yy - 800) ** 2) < 600**2] = 230
    # Four edge notches keep one 4-connected component with a ragged
    # boundary: each notch opens the disc to the outside, so no hole
    # forms and no piece disconnects.
    for x0, y0, x1, y1 in (
        (1330, 770, 1430, 830),
        (770, 1330, 830, 1430),
        (170, 770, 270, 830),
        (770, 170, 830, 270),
    ):
        field[y0:y1, x0:x1] = 0
    payload = _uncompressed_grayscale_tiff(width, height, field.tobytes())
    calls: list[tuple[int, int]] = []
    real_analyse_large = segment_fast.analyse_large

    def spy(
        samples: bytes,
        width: int,
        height: int,
        threshold: int,
        treatment: str | None,
        mount: str | None,
    ) -> object:
        calls.append((width, height))
        return real_analyse_large(samples, width, height, threshold, treatment, mount)

    monkeypatch.setattr(segment, "analyse_large", spy)
    started = time.perf_counter()
    result = _segment_with_dispatch(
        payload,
        threshold=100,
        fast_path_min_pixels=segment.FAST_PATH_MIN_PIXELS,
        monkeypatch=monkeypatch,
    )
    elapsed = time.perf_counter() - started
    assert calls == [(1600, 1600)]
    assert isinstance(result, SegmentedOutline)
    assert elapsed < 5.0
