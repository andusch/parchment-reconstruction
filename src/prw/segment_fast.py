"""Vectorized large-raster analysis for ``prw.segment``.

``prw.segment`` dispatches rasters above ``FAST_PATH_MIN_PIXELS`` here.
The pure-Python path stays the reference for small rasters. This module
must produce byte-identical results to that path: the same threshold
mask, the same treated mask, the same 4-connected regions in the same
scan order, the same enclosed background regions, the same outer-boundary
polygons, the same failure kinds, and the same analysis details. The
parameter blob, the run id, and the stored polygon therefore do not
change when a raster crosses the dispatch bound; only the runtime does.
tests/test_segment_fast.py proves the equivalence on a battery of
synthetic masks, with and without each treatment.

How the identity is kept:

- The threshold mask is the same comparison, vectorized with NumPy.
- Regions come from ``cv2.connectedComponentsWithStats`` with
  ``connectivity=4``. OpenCV labels components in raster scan order and
  labels every zero pixel 0, which matches the pure flood's region order
  and membership; the equivalence test pins this on random masks.
- Region area, bounds, and frame contact come from the component
  statistics, which equal the pure min/max/count over the region.
- Outer boundaries reuse the shared Moore walk in
  ``prw.segment_common`` on an isolated single-component mask, so the
  polygon vertices are produced by the same code as the pure path. The
  walk start is the component's topmost, then leftmost, sample, computed
  from its bounding box instead of a full raster scan.
- The border floods are multi-source 4-connected floods from the frame,
  computed as the union of the candidate mask's components that touch
  the frame. The frame Otsu split and mode reuse the shared pure
  histogram helpers, which only read the one-pixel frame.
- The chebyshev distance to background is ``cv2.distanceTransform`` with
  ``DIST_C``, which equals the pure two-pass distance; the no-background
  raster keeps the pure ``width + height + 1`` sentinel.
- The analysis-details builders mirror ``prw.segment`` field for field;
  the equivalence test compares the canonical JSON of both.

OpenCV is an implementation library here. It is not the decoder (the
decoder name and version stay those of the raster) and it adds no
parameter to the envelope, because the results are identical to the pure
path. This module is internal and not a stable public API.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from prw.segment_common import (
    _FRAME_INSET_DIVISOR,
    _MAT_MODE_OFFSET,
    _SUPPORT_INRADIUS,
    FILL_WITHOUT_4_INTERIOR,
    FRAME_MODE_SUPPORT,
    NOT_ABOVE_FRAME_SPLIT,
    SegmentationFailureKind,
    _frame_mode,
    _frame_split,
    outer_boundary_from_start,
)

type _Outline = tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class _RegionInfo:
    """One region's reviewable facts, without materializing its pixels."""

    area_px: int
    bounds_px: tuple[int, int, int, int]
    touches_frame: bool


@dataclass(frozen=True, slots=True)
class _FastAnalysis:
    """The fast-path mirror of ``prw.segment._MaskAnalysis``."""

    components: tuple[_RegionInfo, ...]
    enclosed_background: tuple[_RegionInfo, ...]
    outlines: tuple[_Outline | None, ...]
    boundary_errors: tuple[str | None, ...]


def _frame_border_labels(labels: np.ndarray) -> np.ndarray:
    """Return the distinct component labels present on the one-pixel frame."""
    border = np.concatenate(
        (
            labels[0, :].ravel(),
            labels[-1, :].ravel(),
            labels[:, 0].ravel(),
            labels[:, -1].ravel(),
        )
    )
    unique: np.ndarray = np.unique(border)
    filtered: np.ndarray = unique[unique != 0]
    return filtered


def _flood_from_frame(candidate: np.ndarray) -> np.ndarray:
    """Mark pixels 4-connected to the frame through ``candidate`` samples.

    This is the vectorized form of the pure multi-source flood: the
    reached set is the union of the candidate mask's 4-connected
    components that touch the one-pixel frame.
    """
    _count, labels = cv2.connectedComponents(candidate, connectivity=4)
    frame_labels = _frame_border_labels(labels)
    reached: np.ndarray = np.isin(labels, frame_labels)
    return reached


def _chebyshev_fast(mask: np.ndarray, width: int, height: int) -> np.ndarray:
    """Chebyshev distance to the nearest background sample, as int32.

    Equals the pure two-pass distance. A raster with no background sample
    keeps the pure sentinel ``width + height + 1`` on every sample.
    """
    if not mask.any():
        result: np.ndarray = np.zeros((height, width), dtype=np.int32)
        return result
    if mask.all():
        result = np.full((height, width), width + height + 1, dtype=np.int32)
        return result
    dist = cv2.distanceTransform(mask, cv2.DIST_C, 3)
    result = dist.astype(np.int32)
    return result


def _clear_border_mount_fast(
    samples: bytes,
    samples_arr: np.ndarray,
    mask: np.ndarray,
    width: int,
    height: int,
) -> None:
    """Reclassify the border-connected darker side of the frame split."""
    ceiling = _frame_split(samples, width, height)
    reached = _flood_from_frame((samples_arr <= ceiling).astype(np.uint8))
    mask[reached] = 0


def _drop_mat_residue_fast(mask: np.ndarray, width: int, height: int) -> None:
    """Reclassify speckle and frame-hugging foreground as mat.

    The per-component test is the pure one: a kept component has some
    sample whose chebyshev distance to background is greater than
    ``_SUPPORT_INRADIUS`` and some sample farther from the frame than
    ``min(width, height) // _FRAME_INSET_DIVISOR``. Components are
    independent, so the per-label decisions match the pure scan-order
    loop exactly.
    """
    limit = min(width, height) // _FRAME_INSET_DIVISOR
    distance = _chebyshev_fast(mask, width, height)
    count, labels, stats, _centroids = cv2.connectedComponentsWithStats(
        mask, connectivity=4
    )
    if count <= 1:
        return
    keep = np.zeros(count, dtype=bool)
    for k in range(1, count):
        left, top, box_w, box_h, _area = (int(v) for v in stats[k])
        region = labels[top : top + box_h, left : left + box_w] == k
        peak = int(distance[top : top + box_h, left : left + box_w][region].max())
        sub_y = np.arange(top, top + box_h, dtype=np.int64).reshape(-1, 1)
        sub_x = np.arange(left, left + box_w, dtype=np.int64).reshape(1, -1)
        inset = np.minimum(
            np.minimum(sub_x, sub_y),
            np.minimum(width - 1 - sub_x, height - 1 - sub_y),
        )
        max_inset = int(inset[region].max())
        keep[k] = peak > _SUPPORT_INRADIUS and max_inset > limit
    mask[~keep[labels]] = 0


def _apply_frame_mode_support_fast(
    samples: bytes,
    samples_arr: np.ndarray,
    mask: np.ndarray,
    width: int,
    height: int,
) -> None:
    """Clear the border-connected mat and the residue it leaves behind."""
    mode = _frame_mode(samples, width, height)
    ceiling = min(255, mode + _MAT_MODE_OFFSET)
    reached = _flood_from_frame((samples_arr <= ceiling).astype(np.uint8))
    mask[reached] = 0
    mask[(samples_arr <= ceiling) & ~reached] = 1
    _drop_mat_residue_fast(mask, width, height)


def _fill_enclosed_fast(mask: np.ndarray, width: int, height: int) -> None:
    """Fill enclosed background that does not contain a 4-interior sample.

    Border-connected background stays background. The 4-interior test is
    the pure one: a sample whose four edge neighbors belong to the same
    component. Frame rows and columns cannot be interior, matching the
    pure index checks.
    """
    background = (mask == 0).astype(np.uint8)
    count, labels = cv2.connectedComponents(background, connectivity=4)
    if count <= 1:
        return
    frame_labels = _frame_border_labels(labels)
    is_frame = np.zeros(count, dtype=bool)
    is_frame[frame_labels] = True
    lab = labels
    interior = lab > 0
    tmp = np.empty_like(lab)
    tmp[1:, :] = lab[:-1, :]
    tmp[0, :] = -1
    interior &= lab == tmp
    tmp[:-1, :] = lab[1:, :]
    tmp[-1, :] = -1
    interior &= lab == tmp
    tmp[:, 1:] = lab[:, :-1]
    tmp[:, 0] = -1
    interior &= lab == tmp
    tmp[:, :-1] = lab[:, 1:]
    tmp[:, -1] = -1
    interior &= lab == tmp
    interior_counts = np.bincount(lab[interior].ravel(), minlength=count)
    fill = np.zeros(count, dtype=bool)
    for k in range(1, count):
        if not is_frame[k] and interior_counts[k] == 0:
            fill[k] = True
    if fill.any():
        mask[fill[labels]] = 1


def _analyse_fast(mask: np.ndarray, width: int, height: int) -> _FastAnalysis:
    """Enumerate components, enclosed background, and candidate traces."""
    count, labels, stats, _centroids = cv2.connectedComponentsWithStats(
        mask, connectivity=4
    )
    components: list[_RegionInfo] = []
    outlines: list[_Outline | None] = []
    errors: list[str | None] = []
    # One reusable isolated mask. All non-zero samples always sit inside
    # the previous component's bounding box, so clearing that box between
    # components leaves exactly the current component's samples.
    isolated = bytearray(width * height)
    isolated_view = np.frombuffer(isolated, dtype=np.uint8).reshape(height, width)
    previous_bbox: tuple[int, int, int, int] | None = None
    for k in range(1, count):
        left, top, box_w, box_h, area = (int(v) for v in stats[k])
        touches = (
            left == 0 or top == 0 or left + box_w == width or top + box_h == height
        )
        components.append(
            _RegionInfo(
                area_px=area,
                bounds_px=(left, top, left + box_w - 1, top + box_h - 1),
                touches_frame=touches,
            )
        )
        if previous_bbox is not None:
            p_left, p_top, p_w, p_h = previous_bbox
            isolated_view[p_top : p_top + p_h, p_left : p_left + p_w] = 0
        region = labels[top : top + box_h, left : left + box_w] == k
        isolated_view[top : top + box_h, left : left + box_w] = region
        previous_bbox = (left, top, box_w, box_h)
        # The walk start is the topmost, then leftmost, component sample:
        # the first component sample in the bounding box's top row.
        first_row = np.flatnonzero(region[0])
        start = (left + int(first_row[0]), top)
        try:
            corners = outer_boundary_from_start(isolated, width, height, start)
            error: str | None = None
        except RuntimeError as exc:
            # The trace failure is recorded in the structured result. It
            # is not converted into an empty successful segmentation.
            corners = None
            error = str(exc)
        outlines.append(corners)
        errors.append(error)
    del labels
    background = (mask == 0).astype(np.uint8)
    bg_count, _bg_labels, bg_stats, _bg_centroids = cv2.connectedComponentsWithStats(
        background, connectivity=4
    )
    enclosed: list[_RegionInfo] = []
    for k in range(1, bg_count):
        left, top, box_w, box_h, area = (int(v) for v in bg_stats[k])
        touches = (
            left == 0 or top == 0 or left + box_w == width or top + box_h == height
        )
        if touches:
            continue
        enclosed.append(
            _RegionInfo(
                area_px=area,
                bounds_px=(left, top, left + box_w - 1, top + box_h - 1),
                touches_frame=False,
            )
        )
    return _FastAnalysis(
        components=tuple(components),
        enclosed_background=tuple(enclosed),
        outlines=tuple(outlines),
        boundary_errors=tuple(errors),
    )


def _failure_kind_fast(
    analysis: _FastAnalysis,
) -> SegmentationFailureKind | None:
    if not analysis.components:
        return "no_foreground"
    if len(analysis.components) != 1:
        return "multiple_components"
    if analysis.enclosed_background:
        return "hole"
    if analysis.outlines[0] is None:
        return "degenerate_boundary"
    return None


def _region_details_fast(
    index: int,
    region: _RegionInfo,
    *,
    role: str,
    outline: _Outline | None = None,
    error: str | None = None,
) -> dict[str, object]:
    details: dict[str, object] = {
        "region_index": index,
        "role": role,
        "area_px": region.area_px,
        "bounds_px": list(region.bounds_px),
        "touches_frame": region.touches_frame,
    }
    if outline is not None:
        details["candidate_outline_px"] = outline
    if error is not None:
        details["boundary_error"] = error
    return details


def _analysis_details_fast(
    analysis: _FastAnalysis,
    kind: SegmentationFailureKind | None,
) -> dict[str, object]:
    """Mirror ``prw.segment._analysis_details`` field for field."""
    details: dict[str, object] = {
        "status": (
            "analysed"
            if kind is None
            else "partial"
            if analysis.components
            else "failed"
        ),
        "component_count": len(analysis.components),
        "candidate_regions": [
            _region_details_fast(
                index,
                region,
                role="candidate_fragment_region",
                outline=analysis.outlines[index],
                error=analysis.boundary_errors[index],
            )
            for index, region in enumerate(analysis.components)
        ],
        "enclosed_background_regions": [
            _region_details_fast(
                index,
                region,
                role="preserved_damage_region",
            )
            for index, region in enumerate(analysis.enclosed_background)
        ],
        "damage_preserved": True,
        "invented_support": False,
        "invented_ink": False,
        "alternatives": ["human_review", "caller_selected_reprocessing"],
    }
    if kind is not None:
        details["failure_kind"] = kind
    return details


def _success_details_fast(analysis: _FastAnalysis) -> dict[str, object]:
    """Mirror ``prw.segment._success_details`` field for field."""
    if len(analysis.components) != 1:
        return {}
    outline = analysis.outlines[0]
    if outline is None:
        return {}
    region = analysis.components[0]
    uncertainty: dict[str, object] = {}
    alternatives: list[str] = []
    if len(outline) > 4:
        uncertainty["boundary_uncertainty_px"] = 1.0
        alternatives.append("human_outline_correction")
    if region.touches_frame:
        uncertainty["frame_contact"] = "support_boundary_not_observed"
        alternatives.append("explicit_border_mount_treatment")
    if not uncertainty:
        return {}
    uncertainty["alternatives"] = alternatives
    return {"uncertainty": uncertainty}


def _combined_details_fast(
    prepared: _FastAnalysis,
    raw: _FastAnalysis,
    kind: SegmentationFailureKind | None,
    *,
    treatment_changed: bool,
) -> dict[str, object]:
    """Mirror ``prw.segment._combined_details`` field for field."""
    details = (
        _analysis_details_fast(prepared, kind)
        if kind is not None
        else _success_details_fast(prepared)
    )
    if treatment_changed:
        details["source_mask_before_treatment"] = _analysis_details_fast(raw, None)
        details["treatment_effect"] = "caller_requested"
    return details


def _prepared_masks(
    samples: bytes,
    width: int,
    height: int,
    threshold: int,
    treatment: str | None,
    mount: str | None,
) -> tuple[np.ndarray, np.ndarray, bool]:
    """Return the raw mask, the treated mask, and whether treatment changed it.

    The treatments apply in the pure order: the border mount first, then
    the enclosed-background fill.
    """
    samples_arr = np.frombuffer(samples, dtype=np.uint8).reshape(height, width)
    raw = (samples_arr >= threshold).astype(np.uint8)
    prepared = raw.copy()
    if mount == NOT_ABOVE_FRAME_SPLIT:
        _clear_border_mount_fast(samples, samples_arr, prepared, width, height)
    elif mount == FRAME_MODE_SUPPORT:
        _apply_frame_mode_support_fast(samples, samples_arr, prepared, width, height)
    if treatment == FILL_WITHOUT_4_INTERIOR:
        _fill_enclosed_fast(prepared, width, height)
    return raw, prepared, not np.array_equal(raw, prepared)


def analyse_large(
    samples: bytes,
    width: int,
    height: int,
    threshold: int,
    treatment: str | None,
    mount: str | None,
) -> tuple[
    SegmentationFailureKind | None,
    dict[str, object],
    _Outline | None,
]:
    """Analyse one large raster, byte-identically to the pure path.

    Returns the failure kind (``None`` on success), the analysis details
    for the parameter blob, and the winning outline's corners when the
    run succeeds.
    """
    raw, prepared, treatment_changed = _prepared_masks(
        samples, width, height, threshold, treatment, mount
    )
    raw_analysis = _analyse_fast(raw, width, height)
    prepared_analysis = (
        _analyse_fast(prepared, width, height) if treatment_changed else raw_analysis
    )
    kind = _failure_kind_fast(prepared_analysis)
    details = _combined_details_fast(
        prepared_analysis,
        raw_analysis,
        kind,
        treatment_changed=treatment_changed,
    )
    corners = prepared_analysis.outlines[0] if kind is None else None
    return kind, details, corners
