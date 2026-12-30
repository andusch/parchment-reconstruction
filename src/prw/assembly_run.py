"""Headless assembly search from an image pool.

``AssemblyRequest`` is the measured scale, the page-size prior, N, and the
pool. ``AssemblyOutcome`` is the search this module ran. A completed search
cites the pairwise joins and the millimetre outlines it used. A failed
search emits no placement. Rank is not stored on an assembly.

This module does not import the benchmark generator or the recall writers,
and it does not read a BenchmarkLabel store. A path whose JSON is a join
label is refused before the search. The page frame keeps the ``cli-page``
owner kind so its content id stays the id the console has always written.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from prw.assembly_rank import physical_assembly_order
from prw.assembly_search import (
    AssemblySearch,
    AssemblySearchLog,
    FailedAssemblySearch,
    FragmentOutline,
)
from prw.edge_chord import ChordEdges, EdgeChordLog, FailedEdgeChord
from prw.frames import CoordinateFrame, PageFrame
from prw.identity import content_id
from prw.ingest import (
    MAX_INPUT_BYTES,
    IntegrityFailure,
    UnsupportedMediaType,
)
from prw.lossless_tiff import TiffDecodeFailure
from prw.outlines import Fragment
from prw.pairwise_join import (
    FailedPairwiseJoin,
    FragmentChords,
    PairwiseJoinLog,
    PairwiseJoins,
)
from prw.pillow_raster import RasterDecodeFailure
from prw.provenance import AlgorithmRun, AssemblyContent, StatusEvent, StatusStream
from prw.scale import CallerScale, ScaledOutline, ScaleLog
from prw.segment import (
    FailedSegmentation,
    SegmentationLog,
    SegmentedOutline,
    pool_project_id,
)

AssemblyStop = (
    IntegrityFailure
    | UnsupportedMediaType
    | TiffDecodeFailure
    | RasterDecodeFailure
    | FailedSegmentation
    | FailedEdgeChord
    | FailedPairwiseJoin
)


@dataclass(frozen=True, slots=True)
class AssemblyRequest:
    """One assembly search. Tolerances and the page range are caller input.

    ``images`` is ``(path, label)`` pairs. ``claimed_ppi`` is refused: a
    claimed resolution does not populate calibration. ``refuse_message`` is
    the text raised when a pool path is a BenchmarkLabel join file.
    """

    images: tuple[tuple[Path, str], ...]
    refuse_message: str
    foreground_threshold: int
    code_version: str
    pixels_per_mm: float | None
    uncertainty: float | None
    claimed_ppi: float | None
    minimum_edge_length_mm: float
    enclosed_background_treatment: str | None
    border_mount_treatment: str | None
    n: int | None
    translation_tolerance_mm: float | None
    rotation_tolerance_radians: float | None
    min_width_mm: float | None
    max_width_mm: float | None
    min_height_mm: float | None
    max_height_mm: float | None


@dataclass(frozen=True, slots=True)
class AssemblyInputs:
    """Joins and millimetre outlines for one completed proposal.

    ``joins`` are the pairwise rows. They are not BenchmarkLabel rows.
    """

    joins: PairwiseJoins
    outlines: tuple[FragmentOutline, ...]
    chords: tuple[FragmentChords, ...]


@dataclass(frozen=True, slots=True)
class AssemblyOutcome:
    """The search, or the earlier stop that meant the search did not run.

    ``inputs`` is set when the pairwise proposal completed, including when
    the search itself then failed. ``stop`` is set when segmentation, the
    chord trace, or the pairwise proposal stopped the run. A missing page
    frame is a failed search with ``inputs`` left unset.
    """

    search: AssemblySearch | FailedAssemblySearch | None
    inputs: AssemblyInputs | None
    stop: AssemblyStop | None


@dataclass(frozen=True, slots=True)
class _MillimetrePool:
    """Scaled outlines and the chords used to propose joins."""

    chords: tuple[FragmentChords, ...]
    outlines: tuple[FragmentOutline, ...]


def run_assembly(request: AssemblyRequest) -> AssemblyOutcome:
    """Search assemblies from the image pool.

    A BenchmarkLabel path is refused before the search. Label rows are not
    passed into ``prw.assembly_search``. A missing page frame, a missing N,
    or a non-millimetre outline fails the search and emits no placement.
    """
    for path, _label in request.images:
        _refuse_join_label_path(path, request.refuse_message)
    _require_scale_choice(request)
    _refuse_claimed_calibration(request)
    page = _page_frame(request)
    if request.pixels_per_mm is None or page is None:
        return AssemblyOutcome(
            search=_failed_assembly_search(request),
            inputs=None,
            stop=None,
        )
    built = _millimetre_pool(request)
    if not isinstance(built, _MillimetrePool):
        return AssemblyOutcome(search=None, inputs=None, stop=built)
    proposed = PairwiseJoinLog().propose(
        built.chords,
        code_version=request.code_version,
        recorded_at=_utc_now(),
    )
    if isinstance(proposed, FailedPairwiseJoin):
        return AssemblyOutcome(search=None, inputs=None, stop=proposed)
    searched = AssemblySearchLog().search(
        proposed.joins,
        proposed.transforms,
        (proposed.run,),
        proposed.proposed,
        built.outlines,
        page[0],
        page[1],
        n=request.n,
        translation_tolerance_mm=request.translation_tolerance_mm,
        rotation_tolerance_radians=request.rotation_tolerance_radians,
        code_version=request.code_version,
        recorded_at=_utc_now(),
    )
    return AssemblyOutcome(
        search=searched,
        inputs=AssemblyInputs(proposed, built.outlines, built.chords),
        stop=None,
    )


def page_frame_for_request(
    request: AssemblyRequest,
) -> tuple[PageFrame, CoordinateFrame] | None:
    """The caller page-size prior, or None when a bound is missing.

    The ranges are a prior. They are not a historical page size.
    """
    return _page_frame(request)


def ordered_assemblies(
    hypotheses: Sequence[object],
    runs: Sequence[AlgorithmRun],
    events: StatusStream | Sequence[StatusEvent],
) -> tuple[AssemblyContent, ...]:
    """Return the physical assembly order.

    A join in ``hypotheses`` is refused. Rank is not stored on the assembly.
    """
    return physical_assembly_order(hypotheses, runs, events)


def _failed_assembly_search(request: AssemblyRequest) -> FailedAssemblySearch:
    result = AssemblySearchLog().search(
        (),
        (),
        (),
        (),
        (),
        None,
        None,
        n=request.n,
        translation_tolerance_mm=request.translation_tolerance_mm,
        rotation_tolerance_radians=request.rotation_tolerance_radians,
        code_version=request.code_version,
        recorded_at=_utc_now(),
    )
    if not isinstance(result, FailedAssemblySearch):
        raise ValueError("A missing page frame emits no placement.")
    return result


def _millimetre_pool(request: AssemblyRequest) -> _MillimetrePool | AssemblyStop:
    chords: list[FragmentChords] = []
    outlines: list[FragmentOutline] = []
    for path, label in request.images:
        presented = _presented_bytes(path)
        segmented = _segment_presented(request, presented, label)
        if not isinstance(segmented, SegmentedOutline):
            return segmented
        scaled = _apply_scale(segmented, request)
        traced = _trace(scaled, request)
        if isinstance(traced, FailedEdgeChord):
            return traced
        fragment = segmented.fragment.confirm()
        chords.append(
            FragmentChords(
                fragment=fragment,
                frame=traced.frame,
                edges=traced.edges,
                envelope=traced.run.provenance,
                observation=scaled.observation,
                transform=scaled.transform,
                outline=scaled.outline.polygon,
            )
        )
        outlines.append(_fragment_outline(fragment, scaled))
    return _MillimetrePool(chords=tuple(chords), outlines=tuple(outlines))


def _fragment_outline(fragment: Fragment, scaled: ScaledOutline) -> FragmentOutline:
    return FragmentOutline(
        fragment=fragment,
        frame=scaled.frame,
        outline=scaled.outline,
        observation=scaled.observation,
    )


def _page_frame(
    request: AssemblyRequest,
) -> tuple[PageFrame, CoordinateFrame] | None:
    min_width = request.min_width_mm
    max_width = request.max_width_mm
    min_height = request.min_height_mm
    max_height = request.max_height_mm
    if (
        min_width is None
        or max_width is None
        or min_height is None
        or max_height is None
    ):
        return None
    bounds = (min_width, max_width, min_height, max_height)
    frame = CoordinateFrame.page_global_mm(
        owner_id=content_id({"kind": "cli-page", "bounds": bounds})
    )
    return (
        PageFrame.create(
            frame,
            min_width_mm=min_width,
            max_width_mm=max_width,
            min_height_mm=min_height,
            max_height_mm=max_height,
        ),
        frame,
    )


def _presented_bytes(path: Path) -> bytes:
    """Read one fixture image that exists on disk.

    A missing path is an error that lists the fragment names in the sibling
    image manifest. This reader does not open a BenchmarkLabel file.
    """
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        raise ValueError(_missing_image_message(path)) from exc
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError(
            f"The image path exceeds the {MAX_INPUT_BYTES}-byte input cap."
        )
    return data


def _manifest_fragment_names(path: Path) -> list[str]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("An image manifest is JSON.") from exc
    images = loaded.get("images") if isinstance(loaded, dict) else None
    if not isinstance(images, list):
        raise ValueError("An image manifest lists images.")
    names: list[str] = []
    for entry in images:
        if not isinstance(entry, dict):
            raise ValueError("An image manifest lists images.")
        if entry.get("role") != "fragment":
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not _is_fragment_file_name(name):
            raise ValueError("An image manifest names each fragment file.")
        names.append(name)
    return names


def _is_fragment_file_name(name: str) -> bool:
    return (
        name == Path(name).name
        and name.startswith("fragment-")
        and name.endswith(".tif")
        and name != "fragment-.tif"
    )


def _fragment_names(directory: Path) -> list[str]:
    manifest_path = directory / "image_manifest.json"
    if manifest_path.is_file():
        return _manifest_fragment_names(manifest_path)
    if not directory.is_dir():
        return []
    return sorted(
        path.name
        for path in directory.iterdir()
        if path.is_file() and _is_fragment_file_name(path.name)
    )


def _missing_image_message(path: Path) -> str:
    present = _fragment_names(path.parent)
    if not present:
        return f"{path} is not a fixture image."
    listed = ", ".join(present)
    return f"{path} is not a fixture image. Fragment files: {listed}."


def _segment_presented(
    request: AssemblyRequest,
    presented: bytes,
    label: str,
) -> AssemblyStop | SegmentedOutline:
    return SegmentationLog().segment(
        presented,
        project_id=pool_project_id(label),
        label=label,
        foreground_threshold=request.foreground_threshold,
        code_version=request.code_version,
        recorded_at=_utc_now(),
        enclosed_background_treatment=request.enclosed_background_treatment,
        border_mount_treatment=request.border_mount_treatment,
    )


def _require_scale_choice(request: AssemblyRequest) -> None:
    claimed = request.claimed_ppi
    if claimed is not None and (
        request.pixels_per_mm is not None or request.uncertainty is not None
    ):
        raise ValueError("claimed_resolution_ppi is not a measured pixels_per_mm.")
    if (request.pixels_per_mm is None) != (request.uncertainty is None):
        raise ValueError("pixels_per_mm and uncertainty are supplied together.")


def _refuse_claimed_calibration(request: AssemblyRequest) -> None:
    if request.claimed_ppi is not None:
        raise ValueError("A claimed resolution does not populate calibration.")


def _apply_scale(
    segmented: SegmentedOutline, request: AssemblyRequest
) -> ScaledOutline:
    pixels_per_mm = request.pixels_per_mm
    uncertainty = request.uncertainty
    if pixels_per_mm is None or uncertainty is None:
        raise ValueError("pixels_per_mm and uncertainty are supplied together.")
    scaled = ScaleLog().apply(
        segmented.outline,
        segmented.frame,
        CallerScale(
            pixels_per_mm=pixels_per_mm,
            uncertainty=uncertainty,
            producer="human",
        ),
        source_hashes=segmented.run.provenance.source_hashes,
        code_version=segmented.run.provenance.code_version,
        decoder_name=segmented.run.provenance.decoder_name,
        decoder_version=segmented.run.provenance.decoder_version,
        recorded_at=_utc_now(),
    )
    if not isinstance(scaled, ScaledOutline):
        raise ValueError("A supplied scale stores a millimetre outline.")
    return scaled


def _trace(
    scaled: ScaledOutline,
    request: AssemblyRequest,
) -> ChordEdges | FailedEdgeChord:
    """Trace chords. Assembly search does not subsample the contour.

    A zero millimetre minimum still lists every positive-length side.
    """
    return EdgeChordLog().build(
        scaled.outline,
        scaled.frame,
        scaled.run.provenance,
        minimum_edge_length_mm=request.minimum_edge_length_mm,
        code_version=request.code_version,
        recorded_at=_utc_now(),
    )


def _refuse_join_label_path(path: Path, message: str) -> None:
    if not path.is_file():
        return
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return
    if _contains_join_label(loaded):
        raise ValueError(message)


def _contains_join_label(value: object) -> bool:
    if isinstance(value, dict):
        return value.get("kind") == "join"
    if isinstance(value, list):
        return any(
            isinstance(item, dict) and item.get("kind") == "join" for item in value
        )
    return False


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
