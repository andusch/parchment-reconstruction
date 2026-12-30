"""Split one multi-fragment sheet scan into per-fragment outlines.

A group scan holds several physical pieces in one frame. The single-
fragment segmenter (``prw.segment``) refuses such a raster with
``multiple_components``; this module is the Ticket 2 path for it. The
algorithm is ``sheet_split`` version ``1`` and it is deterministic:
``random_seed`` is omitted.

Input goes through the same ingest and decoder dispatch as
``prw.segment``: classic TIFF reads through ``prw.fixture_tiff`` then
``prw.lossless_tiff``, PNG and JPEG through ``prw.pillow_raster``. The
presented bytes are never modified.

The foreground mask is thresholded with an explicit polarity:
``foreground="light"`` marks samples greater than or equal to
``foreground_threshold`` (the ``prw.segment`` convention), and
``foreground="dark"`` marks samples strictly below it, for dark pieces
on a light scanner background. Components are 4-connected, found with
``cv2.connectedComponentsWithStats`` in raster scan order. Every
component with area at least ``min_component_area_px`` becomes one
fragment, unless its outer contour is degenerate. Each outline is the
component's external contour from ``cv2.findContours`` with
``RETR_EXTERNAL`` and ``CHAIN_APPROX_SIMPLE``, in the sheet's single
``source_pixels`` frame, as a ``FragmentOutlineRevision`` with producer
``machine`` and epistemic class ``interpretation``. Enclosed background
inside a piece does not fail the split; the external contour ignores it
and the global enclosed-background count is recorded. Components below
the minimum area and degenerate contours are excluded and counted, never
silently dropped.

Fragment labels are ``<label_prefix>-NNNN``, numbered from 1 in scan
order over the kept components, so a fragment id is deterministic for
the same input and parameters. One ``AlgorithmRun`` groups the whole
sheet; every outline cites it. The provenance envelope records the
source hash, the full parameter blob and its SHA-256, the algorithm name
and version, the OpenCV version, the decoder name and version, and the
code version. The parameter blob carries the split parameters and a
compact per-component summary (label, bounds, area, frame contact,
vertex count); the polygons themselves live on the outline rows.

``write_fragment_crops`` writes optional per-fragment PNG derivatives
and a manifest for inspection or for piping into ``prw rank --image``.
When the polarity is ``dark`` the crops are inverted so the piece is
bright on a dark background, which is what the rank pool's segmenter
expects; the manifest records the normalization and the equivalent rank
threshold. The source sheet is never modified. A crop is a bbox crop of
the decoded grayscale, so a piece with enclosed background can fail
re-segmentation downstream with ``hole``; that is a known limitation,
not a silent repair.

This module is internal. It is not a stable public API.
"""

from __future__ import annotations

import io
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from PIL import Image

from prw.fixture_tiff import FixtureSamples, read_fixture_tiff
from prw.frames import CoordinateFrame
from prw.identity import ABSENT, canonical_json, content_id, write_new_file
from prw.ingest import (
    IntegrityFailure,
    MediaType,
    VerifiedBytes,
    ingest_bytes,
)
from prw.lossless_tiff import (
    DECODER_NAME as LOSSLESS_DECODER_NAME,
)
from prw.lossless_tiff import (
    DECODER_VERSION as LOSSLESS_DECODER_VERSION,
)
from prw.lossless_tiff import (
    DecodedRaster,
    TiffDecodeFailure,
    read_lossless_tiff,
)
from prw.outlines import Fragment, FragmentOutlineRevision, OutlineRevisionLog
from prw.pillow_raster import (
    DECODER_NAME as PILLOW_DECODER_NAME,
)
from prw.pillow_raster import (
    DECODER_VERSION as PILLOW_DECODER_VERSION,
)
from prw.pillow_raster import (
    PillowRaster,
    RasterDecodeFailure,
    read_pillow_raster,
)
from prw.provenance import (
    AlgorithmRun,
    ProvenanceEnvelope,
    StatusEvent,
    StatusStream,
)

ALGORITHM_NAME = "sheet_split"
ALGORITHM_VERSION = "1"
DEFAULT_MIN_COMPONENT_AREA_PX = 100
_CONNECTIVITY = 4

Foreground = Literal["dark", "light"]


@dataclass(frozen=True, slots=True)
class SheetFragment:
    """One kept component: its fragment, outline, and reviewable facts."""

    fragment: Fragment
    outline: FragmentOutlineRevision
    proposed: StatusEvent
    label: str
    bounds_px: tuple[int, int, int, int]
    area_px: int
    touches_frame: bool


@dataclass(frozen=True, slots=True)
class SheetSplit:
    """One completed ``sheet_split`` run over one source image."""

    run: AlgorithmRun
    frame: CoordinateFrame
    source_id: uuid.UUID
    content_hash: str
    media_type: MediaType
    width: int
    height: int
    samples: bytes
    decoder_name: str
    decoder_version: str
    foreground: Foreground
    foreground_threshold: int
    min_component_area_px: int
    fragments: tuple[SheetFragment, ...]
    component_count: int
    excluded_below_min_area: int
    excluded_degenerate: int
    enclosed_background_regions: int

    def __post_init__(self) -> None:
        if self.run.status != "completed" or self.run.attempt_id is not None:
            raise ValueError("A completed split run has no attempt_id.")
        if self.frame.kind != "source_pixels":
            raise ValueError("A split outline is in source_pixels.")
        if not self.fragments:
            raise ValueError("A completed split keeps at least one fragment.")
        for item in self.fragments:
            if item.outline.run_id != self.run.id:
                raise ValueError("Each outline cites the completed split run.")
            if item.outline.frame_id != self.frame.id:
                raise ValueError("Each outline cites the sheet's pixel frame.")
            if item.outline.epistemic_class != "interpretation":
                raise ValueError("A split outline's class is interpretation.")
            if item.outline.producer != "machine":
                raise ValueError("A split outline has producer machine.")
            if item.proposed.status != "proposed":
                raise ValueError("Insert appends proposed on the outline.")
            if item.proposed.target_id != item.outline.id:
                raise ValueError("The proposed event cites its outline.")


@dataclass(frozen=True, slots=True)
class SheetSplitInputFailure:
    """A refused input, with the split's provenance envelope.

    Not an outline, not a hypothesis, and not an epistemic class. The
    presented bytes are not modified.
    """

    stage: Literal["ingest", "decode"]
    kind: str
    presented_hash: str
    provenance: ProvenanceEnvelope


@dataclass(frozen=True, slots=True)
class FailedSheetSplit:
    """A failed run that kept no fragment, under its own id.

    ``run.attempt_id`` is set, and the run id is not the id a later
    completed run of the same inputs would take.
    """

    run: AlgorithmRun
    kind: Literal["no_components"]

    def __post_init__(self) -> None:
        if self.run.status != "failed" or self.run.attempt_id is None:
            raise ValueError("A failed split stores a failed run and attempt_id.")


SheetSplitResult = (
    IntegrityFailure | SheetSplitInputFailure | FailedSheetSplit | SheetSplit
)

type _Raster = FixtureSamples | DecodedRaster | PillowRaster

type _Pending = tuple[
    str,
    tuple[int, int, int, int],
    int,
    bool,
    tuple[tuple[float, float], ...],
]


def _require_threshold(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("foreground_threshold is an integer from 0 through 255.")
    if value < 0 or value > 255:
        raise ValueError("foreground_threshold is an integer from 0 through 255.")
    return value


def _require_foreground(value: object) -> Foreground:
    if value == "dark":
        return "dark"
    if value == "light":
        return "light"
    raise ValueError("foreground is dark or light.")


def _require_min_area(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("min_component_area_px is a positive integer.")
    if value < 1:
        raise ValueError("min_component_area_px is a positive integer.")
    return value


def _require_prefix(value: object) -> str:
    if not isinstance(value, str) or value == "":
        raise ValueError("label_prefix is a non-empty string.")
    return value


def _read_raster(
    presented: bytes | bytearray, media_type: MediaType
) -> _Raster | TiffDecodeFailure | RasterDecodeFailure:
    """Read the raster with the decoder the ingested media type names.

    The same dispatch as ``prw.segment``: TIFF keeps the fixture-then-
    lossless path, PNG and JPEG go to ``prw.pillow_raster``.
    """
    if media_type == "image/tiff":
        fixture = read_fixture_tiff(presented)
        if isinstance(fixture, FixtureSamples):
            return fixture
        return read_lossless_tiff(presented)
    return read_pillow_raster(presented, media_type)


def _parameters(
    *,
    foreground: Foreground,
    threshold: int,
    min_area: int,
    component_count: int | None = None,
    kept: tuple[dict[str, object], ...] | None = None,
    excluded_below_min_area: int | None = None,
    excluded_degenerate: int | None = None,
    enclosed_background_regions: int | None = None,
    input_failure: dict[str, str] | None = None,
) -> dict[str, object]:
    parameters: dict[str, object] = {
        "foreground": foreground,
        "foreground_threshold": threshold,
        "min_component_area_px": min_area,
        "connectivity": _CONNECTIVITY,
        "contour_approximation": "chain_approx_simple",
        "opencv_version": cv2.__version__,
    }
    if component_count is not None:
        parameters["component_count"] = component_count
    if kept is not None:
        parameters["kept_component_count"] = len(kept)
        parameters["components"] = list(kept)
    if excluded_below_min_area is not None:
        parameters["excluded_below_min_area"] = excluded_below_min_area
    if excluded_degenerate is not None:
        parameters["excluded_degenerate"] = excluded_degenerate
    if enclosed_background_regions is not None:
        parameters["enclosed_background_regions"] = enclosed_background_regions
    if input_failure is not None:
        parameters["input_failure"] = input_failure
        parameters["damage_preserved"] = True
        parameters["invented_support"] = False
        parameters["invented_ink"] = False
    return parameters


def _envelope(
    content_hash: str,
    parameters: dict[str, object],
    code_version: str,
    decoder_name: str,
    decoder_version: str,
) -> ProvenanceEnvelope:
    return ProvenanceEnvelope.create(
        source_hashes=(content_hash,),
        parameters=parameters,
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=decoder_name,
        decoder_version=decoder_version,
    )


def _input_failure(
    *,
    stage: Literal["ingest", "decode"],
    kind: str,
    presented_hash: str,
    foreground: Foreground,
    threshold: int,
    min_area: int,
    code_version: str,
    decoder_name: str,
    decoder_version: str,
) -> SheetSplitInputFailure:
    envelope = _envelope(
        presented_hash,
        _parameters(
            foreground=foreground,
            threshold=threshold,
            min_area=min_area,
            input_failure={"stage": stage, "kind": kind},
        ),
        code_version,
        decoder_name,
        decoder_version,
    )
    return SheetSplitInputFailure(
        stage=stage,
        kind=kind,
        presented_hash=presented_hash,
        provenance=envelope,
    )


def _enclosed_background_count(mask: np.ndarray) -> int:
    """Count 4-connected background regions that do not touch the frame."""
    background = (mask == 0).astype(np.uint8)
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
        background, connectivity=_CONNECTIVITY
    )
    height, width = mask.shape
    enclosed = 0
    for k in range(1, count):
        left, top, box_w, box_h = (int(v) for v in stats[k][:4])
        touches = (
            left == 0 or top == 0 or left + box_w == width or top + box_h == height
        )
        if not touches:
            enclosed += 1
    return enclosed


def split_sheet(
    presented: bytes | bytearray,
    *,
    label_prefix: str,
    foreground_threshold: int,
    foreground: Foreground,
    min_component_area_px: int,
    code_version: str,
    recorded_at: str,
    project_id: uuid.UUID | None = None,
    expected_hash: str | None = None,
) -> SheetSplitResult:
    """Split ``presented`` into per-fragment outlines, or refuse it.

    ``presented`` is not modified. ``project_id`` is stored on every
    fragment; when it is None each fragment's project id is derived from
    the source hash, mirroring the headless pool convention. The label
    prefix names the fragments ``<prefix>-NNNN`` in scan order.
    """
    if not isinstance(presented, bytes | bytearray):
        raise TypeError("Sheet splitting reads caller-supplied bytes.")
    threshold = _require_threshold(foreground_threshold)
    polarity = _require_foreground(foreground)
    min_area = _require_min_area(min_component_area_px)
    prefix = _require_prefix(label_prefix)
    ingested = ingest_bytes(presented, expected_hash=expected_hash)
    if isinstance(ingested, IntegrityFailure):
        return ingested
    if not isinstance(ingested, VerifiedBytes):
        return _input_failure(
            stage="ingest",
            kind="unsupported_media_type",
            presented_hash=ingested.presented_hash,
            foreground=polarity,
            threshold=threshold,
            min_area=min_area,
            code_version=code_version,
            decoder_name=ABSENT,
            decoder_version=ABSENT,
        )
    raster = _read_raster(presented, ingested.media_type)
    if isinstance(raster, TiffDecodeFailure):
        return _input_failure(
            stage="decode",
            kind=raster.kind,
            presented_hash=ingested.content_hash,
            foreground=polarity,
            threshold=threshold,
            min_area=min_area,
            code_version=code_version,
            decoder_name=LOSSLESS_DECODER_NAME,
            decoder_version=LOSSLESS_DECODER_VERSION,
        )
    if isinstance(raster, RasterDecodeFailure):
        return _input_failure(
            stage="decode",
            kind=raster.kind,
            presented_hash=ingested.content_hash,
            foreground=polarity,
            threshold=threshold,
            min_area=min_area,
            code_version=code_version,
            decoder_name=PILLOW_DECODER_NAME,
            decoder_version=PILLOW_DECODER_VERSION,
        )
    width, height = raster.width, raster.height
    samples_arr = np.frombuffer(raster.samples, dtype=np.uint8).reshape(height, width)
    if polarity == "light":
        mask = (samples_arr >= threshold).astype(np.uint8)
    else:
        mask = (samples_arr < threshold).astype(np.uint8)
    count, labels, stats, _centroids = cv2.connectedComponentsWithStats(
        mask, connectivity=_CONNECTIVITY
    )
    component_count = count - 1
    enclosed = _enclosed_background_count(mask)
    # Phase 1: collect every kept component with its contour.
    kept: list[dict[str, object]] = []
    pending: list[_Pending] = []
    excluded_below = 0
    excluded_degenerate = 0
    for k in range(1, count):
        left, top, box_w, box_h, area = (int(v) for v in stats[k])
        if area < min_area:
            excluded_below += 1
            continue
        region = labels[top : top + box_h, left : left + box_w] == k
        contours, _hierarchy = cv2.findContours(
            region.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        if len(contours) != 1 or len(contours[0]) < 3:
            excluded_degenerate += 1
            continue
        points = contours[0].reshape(-1, 2)
        polygon = tuple((float(x) + left, float(y) + top) for x, y in points)
        touches = (
            left == 0 or top == 0 or left + box_w == width or top + box_h == height
        )
        label = f"{prefix}-{len(pending) + 1:04d}"
        bounds = (left, top, left + box_w - 1, top + box_h - 1)
        pending.append((label, bounds, area, touches, polygon))
        kept.append(
            {
                "label": label,
                "bounds_px": list(bounds),
                "area_px": area,
                "touches_frame": touches,
                "polygon_vertex_count": len(polygon),
            }
        )
    parameters = _parameters(
        foreground=polarity,
        threshold=threshold,
        min_area=min_area,
        component_count=component_count,
        kept=tuple(kept),
        excluded_below_min_area=excluded_below,
        excluded_degenerate=excluded_degenerate,
        enclosed_background_regions=enclosed,
    )
    envelope = _envelope(
        ingested.content_hash,
        parameters,
        code_version,
        raster.decoder_name,
        raster.decoder_version,
    )
    if not pending:
        run = AlgorithmRun.create(envelope, status="failed", started_at=recorded_at)
        return FailedSheetSplit(run=run, kind="no_components")
    # Phase 2: the run exists, so the outline rows can cite it.
    run = AlgorithmRun.create(envelope, status="completed", started_at=recorded_at)
    stored_project = (
        project_id
        if project_id is not None
        else split_project_id(ingested.content_hash)
    )
    frame = CoordinateFrame.source_pixels(owner_id=ingested.id)
    outline_log = OutlineRevisionLog()
    status = StatusStream()
    fragments: list[SheetFragment] = []
    for label, bounds, area, touches, polygon in pending:
        fragment = Fragment.create(project_id=stored_project, label=label)
        outline = FragmentOutlineRevision.create(
            fragment_id=fragment.id,
            frame_id=frame.id,
            polygon=polygon,
            run_id=run.id,
            provenance_id=envelope.id,
        )
        proposed = outline_log.insert(
            status, outline, recorded_at=recorded_at, actor=str(run.id)
        )
        fragments.append(
            SheetFragment(
                fragment=fragment,
                outline=outline,
                proposed=proposed,
                label=label,
                bounds_px=bounds,
                area_px=area,
                touches_frame=touches,
            )
        )
    return SheetSplit(
        run=run,
        frame=frame,
        source_id=ingested.id,
        content_hash=ingested.content_hash,
        media_type=ingested.media_type,
        width=width,
        height=height,
        samples=raster.samples,
        decoder_name=raster.decoder_name,
        decoder_version=raster.decoder_version,
        foreground=polarity,
        foreground_threshold=threshold,
        min_component_area_px=min_area,
        fragments=tuple(fragments),
        component_count=component_count,
        excluded_below_min_area=excluded_below,
        excluded_degenerate=excluded_degenerate,
        enclosed_background_regions=enclosed,
    )


def write_fragment_crops(split: SheetSplit, out_dir: Path) -> dict[str, object]:
    """Write per-fragment PNG crops and a manifest into ``out_dir``.

    Each crop is the component's bounding box of the decoded grayscale.
    When the split polarity is ``dark`` the crop is inverted so the piece
    is bright on a dark background, which is what the rank pool's
    segmenter expects; the manifest records the normalization and the
    equivalent rank threshold (``256 - foreground_threshold``). The
    manifest carries the full provenance envelope fields of the split
    run: source hashes, the full parameter blob and its SHA-256, model
    hash, algorithm name and version, decoder name and version, OpenCV
    version, and code version. Files are created exclusively: an existing
    path is refused, never overwritten. The source sheet is not modified.
    Returns the manifest payload.
    """
    if not isinstance(split, SheetSplit):
        raise TypeError("Crops are written from a completed SheetSplit.")
    out_dir.mkdir(parents=True, exist_ok=True)
    samples_arr = np.frombuffer(split.samples, dtype=np.uint8).reshape(
        split.height, split.width
    )
    normalized = split.foreground == "dark"
    entries: list[dict[str, object]] = []
    for item in split.fragments:
        left, top, right, bottom = item.bounds_px
        crop = samples_arr[top : bottom + 1, left : right + 1]
        if normalized:
            crop = 255 - crop
        buffer = io.BytesIO()
        Image.fromarray(crop, "L").save(buffer, "PNG")
        write_new_file(out_dir / f"{item.label}.png", buffer.getvalue())
        entries.append(
            {
                "label": item.label,
                "file": f"{item.label}.png",
                "fragment_id": str(item.fragment.id),
                "outline_id": str(item.outline.id),
                "bounds_px": list(item.bounds_px),
                "area_px": item.area_px,
                "touches_frame": item.touches_frame,
                "polygon_vertex_count": len(item.outline.polygon),
            }
        )
    rank_threshold = (
        256 - split.foreground_threshold if normalized else split.foreground_threshold
    )
    manifest: dict[str, object] = {
        "record": "sheet_split_manifest",
        "algorithm_name": ALGORITHM_NAME,
        "algorithm_version": ALGORITHM_VERSION,
        "run_id": str(split.run.id),
        "source_hash": split.content_hash,
        "source_hashes": list(split.run.provenance.source_hashes),
        "parameter_blob": split.run.provenance.parameter_blob,
        "parameter_hash": split.run.provenance.parameter_hash,
        "model_hash": split.run.provenance.model_hash,
        "media_type": split.media_type,
        "pixel_width": split.width,
        "pixel_height": split.height,
        "foreground": split.foreground,
        "foreground_threshold": split.foreground_threshold,
        "min_component_area_px": split.min_component_area_px,
        "crops_normalized_to_bright_foreground": normalized,
        "suggested_rank_foreground_threshold": rank_threshold,
        "decoder_name": split.decoder_name,
        "decoder_version": split.decoder_version,
        "code_version": split.run.provenance.code_version,
        "opencv_version": cv2.__version__,
        "fragment_count": len(split.fragments),
        "fragments": entries,
    }
    write_new_file(out_dir / "manifest.json", canonical_json(manifest).encode("utf-8"))
    return manifest


def split_project_id(content_hash: str) -> uuid.UUID:
    """Project id derived for one sheet when no project is supplied."""
    return content_id(["cli-split-sheet", content_hash])
