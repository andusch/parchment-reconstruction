"""Qt-free view of one assembly search.

An assembly is a hypothesis. Rank is its place in the physical order of
one run. Rank 1 is not the page. The page width and height ranges are a
prior, not a historical page size. Placed polygons in this module are in
``page_global_mm``. Fragment-local millimetres stay on the outline until
the placement pose is applied.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from prw.assembly_run import ordered_assemblies
from prw.assembly_search import AssemblySearch, FragmentOutline
from prw.frames import PageFrame
from prw.joins import RigidTransform

ASSEMBLY_REMINDER = "Assembly hypothesis. Rank 1 is not the page."
PAGE_PRIOR = "prior, not a historical page size"
EMPTY_ASSEMBLIES = "No assembly hypothesis was kept. Rank 1 is not the page."

type Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class AssemblyPool:
    """Images and segmentation fields the assemblies dock reads from the pool."""

    images: tuple[tuple[Path, str], ...]
    foreground_threshold: int
    code_version: str
    minimum_edge_length_mm: float
    border_mount_treatment: str | None


@dataclass(frozen=True, slots=True)
class PageBounds:
    """Caller page-size prior in ``page_global_mm``, measured from the origin."""

    min_width_mm: float
    max_width_mm: float
    min_height_mm: float
    max_height_mm: float

    def __post_init__(self) -> None:
        _range(self.min_width_mm, self.max_width_mm, "width")
        _range(self.min_height_mm, self.max_height_mm, "height")


@dataclass(frozen=True, slots=True)
class PagePlacement:
    """One placed fragment polygon in ``page_global_mm``."""

    fragment_id: uuid.UUID
    label: str
    polygon: tuple[Point, ...]

    def __post_init__(self) -> None:
        if self.label == "":
            raise ValueError("A placed fragment has a label.")
        if len(self.polygon) < 3:
            raise ValueError("A placed fragment polygon has at least three points.")
        for point in self.polygon:
            _point(point)


@dataclass(frozen=True, slots=True)
class AssemblyRow:
    """One ranked assembly hypothesis. Rank is not stored on the assembly."""

    rank: int
    assembly_id: uuid.UUID
    score: float
    epistemic_class: Literal["hypothesis"]
    channel: Literal["physical"]
    hypothesis_type: Literal["assembly"]
    producer: Literal["machine"]
    join_ids: tuple[uuid.UUID, ...]
    unplaced_labels: tuple[str, ...]
    placements: tuple[PagePlacement, ...]

    def __post_init__(self) -> None:
        if (
            isinstance(self.rank, bool)
            or not isinstance(self.rank, int)
            or self.rank < 1
        ):
            raise ValueError("An assembly rank is a positive integer.")
        if self.epistemic_class != "hypothesis":
            raise ValueError("An assembly row's epistemic class is hypothesis.")
        if self.channel != "physical" or self.hypothesis_type != "assembly":
            raise ValueError("An assembly row is ranked in the physical channel.")
        if self.producer != "machine":
            raise ValueError("This assembly search has producer machine.")
        if isinstance(self.score, bool) or not isinstance(self.score, int | float):
            raise TypeError("An assembly score is a number.")
        if not math.isfinite(float(self.score)):
            raise ValueError("An assembly score is a finite number.")
        for label in self.unplaced_labels:
            if label == "":
                raise ValueError("An unplaced fragment has a label.")

    def line(self) -> str:
        """One list line. Rank 1 uses the same hypothesis word as every other row."""
        return (
            f"Rank {self.rank} assembly hypothesis  "
            f"producer machine  "
            f"physical score {self.score:g}  "
            f"joins {len(self.join_ids)}  "
            f"unplaced {len(self.unplaced_labels)}"
        )


@dataclass(frozen=True, slots=True)
class PageFrameSketch:
    """The selected assembly hypothesis drawn in ``page_global_mm``."""

    frame: Literal["page_global_mm"]
    min_width_mm: float
    max_width_mm: float
    min_height_mm: float
    max_height_mm: float
    placements: tuple[PagePlacement, ...]

    def __post_init__(self) -> None:
        if self.frame != "page_global_mm":
            raise ValueError("An assembly sketch is in page_global_mm.")
        _range(self.min_width_mm, self.max_width_mm, "width")
        _range(self.min_height_mm, self.max_height_mm, "height")


ACCEPT_ASSEMBLY = "Accept assembly hypothesis"
REJECT_ASSEMBLY = "Reject assembly hypothesis"
DEFER_ASSEMBLY = "Defer assembly hypothesis"
REJECT_CONTAINED_JOIN = "Reject contained join hypothesis"
SELECT_ASSEMBLY = "Select an assembly hypothesis."
NO_CONTAINED_JOIN = "This assembly hypothesis contains no join hypothesis."
ASSEMBLY_ACCEPTED = (
    "Recorded accept on this assembly hypothesis. "
    "Rank 1 is not the page. The other hypotheses stay."
)
ASSEMBLY_REJECTED = (
    "Recorded reject on this assembly hypothesis. "
    "Status rejected-via-ValidationDecision. "
    "The assembly hypothesis stays in the list."
)
ASSEMBLY_DEFERRED = (
    "Recorded defer on this assembly hypothesis. "
    "Rank 1 is not the page. The other hypotheses stay."
)
CONTAINED_JOIN_REJECTED = (
    "Recorded reject on a contained join hypothesis. "
    "Containing assemblies are contested. "
    "Every join is a hypothesis. Rank 1 is not a mate."
)
EDIT_PLACEMENTS = "Edit placements"
EDIT_NOTE = (
    "A move writes a new assembly hypothesis. "
    "The earlier assembly stays. Rank 1 is not the page."
)
PLACEMENT_REVISED = (
    "Recorded a human assembly hypothesis. "
    "The earlier assembly stays. Rank 1 is not the page."
)


def assembly_row_text(
    row: AssemblyRow,
    *,
    status: str | None,
    decision: str | None,
) -> str:
    """List line. An undecided proposed row keeps the search line.

    A later status or a validation word is appended. Rank 1 stays a
    hypothesis. The line does not call it the page.
    """
    base = row.line()
    if decision is not None and decision not in {"accept", "reject", "defer"}:
        raise ValueError("A validation decision is accept, reject, or defer.")
    if (status is None or status == "proposed") and decision is None:
        return base
    parts = [base]
    if status is not None:
        parts.append(f"status {status}")
    if decision is not None:
        parts.append(f"validation {decision}")
    return "  ".join(parts)


def assembly_detail_text(
    row: AssemblyRow,
    page: PageBounds,
    *,
    status: str | None,
    decision: str | None,
) -> str:
    """Selection text plus the current status and the latest decision."""
    text = detail_text(row, page)
    if decision is not None and decision not in {"accept", "reject", "defer"}:
        raise ValueError("A validation decision is accept, reject, or defer.")
    if status is not None:
        text = f"{text} Status {status}."
    if decision is not None:
        text = f"{text} Validation {decision}."
    return text


def assembly_list_heading(count: int) -> str:
    """Name how many assembly hypotheses the list is showing."""
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("An assembly list count is zero or positive.")
    if count == 1:
        return "Showing 1 assembly hypothesis."
    return f"Showing {count} assembly hypotheses."


def detail_text(row: AssemblyRow, page: PageBounds) -> str:
    """Selection text: frame, prior, placed fragments, unplaced fragments, joins."""
    placed = ", ".join(item.label for item in row.placements) or "none"
    unplaced = ", ".join(row.unplaced_labels) or "none"
    joins = ", ".join(str(item) for item in row.join_ids) or "none"
    return (
        f"{ASSEMBLY_REMINDER} "
        f"frame page_global_mm. "
        f"{PAGE_PRIOR}: "
        f"width {page.min_width_mm:g} to {page.max_width_mm:g} mm, "
        f"height {page.min_height_mm:g} to {page.max_height_mm:g} mm. "
        f"Placed fragments: {placed}. "
        f"Unplaced fragments: {unplaced}. "
        f"Contained join hypotheses: {joins}."
    )


def placement_at(
    placements: Sequence[PagePlacement], point: Point
) -> PagePlacement | None:
    """The topmost placed fragment whose polygon contains ``point``.

    Later placements are drawn above earlier ones. A miss returns ``None``.
    """
    found: PagePlacement | None = None
    for item in placements:
        if _contains(item.polygon, point):
            found = item
    return found


def translate_placement(
    placement: PagePlacement, delta_x: float, delta_y: float
) -> PagePlacement:
    """A new polygon shifted in ``page_global_mm``. The input is unchanged."""
    _number(delta_x, "delta_x")
    _number(delta_y, "delta_y")
    return PagePlacement(
        fragment_id=placement.fragment_id,
        label=placement.label,
        polygon=tuple(
            (point[0] + delta_x, point[1] + delta_y) for point in placement.polygon
        ),
    )


def sketch_for(row: AssemblyRow, page: PageBounds) -> PageFrameSketch:
    """The page-frame layer for one selected row."""
    return PageFrameSketch(
        frame="page_global_mm",
        min_width_mm=page.min_width_mm,
        max_width_mm=page.max_width_mm,
        min_height_mm=page.min_height_mm,
        max_height_mm=page.max_height_mm,
        placements=row.placements,
    )


def bounds_from_page(page: PageFrame) -> PageBounds:
    """Copy the prior ranges off a ``PageFrame``."""
    return PageBounds(
        min_width_mm=page.min_width_mm,
        max_width_mm=page.max_width_mm,
        min_height_mm=page.min_height_mm,
        max_height_mm=page.max_height_mm,
    )


def rows_for_search(
    search: AssemblySearch,
    outlines: Sequence[FragmentOutline],
    page: PageFrame,
) -> tuple[AssemblyRow, ...]:
    """Physical order for one completed search. Rank is the position here."""
    by_fragment = {item.fragment.id: item for item in outlines}
    poses = {item.id: item for item in search.poses}
    ordered = ordered_assemblies(search.assemblies, (search.run,), search.proposed)
    rows: list[AssemblyRow] = []
    for rank, assembly in enumerate(ordered, start=1):
        if assembly.page_frame_id != page.id:
            raise ValueError("An assembly cites the page frame it was scored against.")
        score = _physical_score(assembly.scores)
        placed: list[PagePlacement] = []
        for placement in assembly.placements:
            outline = by_fragment.get(placement.fragment_id)
            pose = poses.get(placement.transform_id)
            if outline is None or pose is None:
                raise ValueError("A placement cites its outline and its pose.")
            placed.append(
                PagePlacement(
                    fragment_id=placement.fragment_id,
                    label=outline.fragment.label,
                    polygon=tuple(
                        _apply(point, pose) for point in outline.outline.polygon
                    ),
                )
            )
        unplaced: list[str] = []
        for fragment_id in assembly.unplaced_fragment_ids:
            outline = by_fragment.get(fragment_id)
            if outline is None:
                raise ValueError("An unplaced fragment cites an outline.")
            unplaced.append(outline.fragment.label)
        rows.append(
            AssemblyRow(
                rank=rank,
                assembly_id=assembly.id,
                score=score,
                epistemic_class="hypothesis",
                channel="physical",
                hypothesis_type="assembly",
                producer="machine",
                join_ids=assembly.join_ids,
                unplaced_labels=tuple(unplaced),
                placements=tuple(placed),
            )
        )
    return tuple(rows)


def view_from_rows(rows: Sequence[AssemblyRow], page: PageBounds) -> dict[str, Any]:
    """Display projection. It is not a stored schema and not a new evidence type."""
    return {
        "frame": "page_global_mm",
        "kind": "assemble",
        "page": {
            "max_height_mm": page.max_height_mm,
            "max_width_mm": page.max_width_mm,
            "min_height_mm": page.min_height_mm,
            "min_width_mm": page.min_width_mm,
        },
        "prior": PAGE_PRIOR,
        "reminder": ASSEMBLY_REMINDER,
        "rows": [_row_payload(row) for row in rows],
    }


def rows_from_view(view: Mapping[str, Any]) -> tuple[AssemblyRow, ...]:
    """Rebuild list rows from the worker view. Rank 1 stays a hypothesis."""
    if view.get("kind") != "assemble" or view.get("frame") != "page_global_mm":
        raise ValueError("An assembly view is page_global_mm.")
    if view.get("reminder") != ASSEMBLY_REMINDER or view.get("prior") != PAGE_PRIOR:
        raise ValueError("An assembly view keeps the hypothesis reminder.")
    raw_rows = view.get("rows")
    if not isinstance(raw_rows, list):
        raise ValueError("An assembly view lists rows.")
    rows = tuple(_row_from_payload(item) for item in raw_rows)
    for index, row in enumerate(rows, start=1):
        if row.rank != index:
            raise ValueError("Assembly ranks follow the physical order.")
    return rows


def page_from_view(view: Mapping[str, Any]) -> PageBounds:
    """The prior ranges carried on an assembly view."""
    if view.get("frame") != "page_global_mm":
        raise ValueError("An assembly view is page_global_mm.")
    raw = view.get("page")
    if not isinstance(raw, Mapping):
        raise ValueError("An assembly view has a page prior.")
    return PageBounds(
        min_width_mm=_number(raw.get("min_width_mm"), "min_width_mm"),
        max_width_mm=_number(raw.get("max_width_mm"), "max_width_mm"),
        min_height_mm=_number(raw.get("min_height_mm"), "min_height_mm"),
        max_height_mm=_number(raw.get("max_height_mm"), "max_height_mm"),
    )


def _row_payload(row: AssemblyRow) -> dict[str, Any]:
    return {
        "assembly_id": str(row.assembly_id),
        "channel": row.channel,
        "epistemic_class": row.epistemic_class,
        "hypothesis_type": row.hypothesis_type,
        "join_ids": [str(item) for item in row.join_ids],
        "placements": [
            {
                "fragment_id": str(item.fragment_id),
                "label": item.label,
                "polygon": [[point[0], point[1]] for point in item.polygon],
            }
            for item in row.placements
        ],
        "producer": row.producer,
        "rank": row.rank,
        "score": row.score,
        "unplaced_labels": list(row.unplaced_labels),
    }


def _row_from_payload(item: object) -> AssemblyRow:
    if not isinstance(item, Mapping):
        raise ValueError("An assembly row is an object.")
    if item.get("epistemic_class") != "hypothesis":
        raise ValueError("An assembly row's epistemic class is hypothesis.")
    if item.get("channel") != "physical" or item.get("hypothesis_type") != "assembly":
        raise ValueError("An assembly row is ranked in the physical channel.")
    if item.get("producer") != "machine":
        raise ValueError("This assembly search has producer machine.")
    rank = item.get("rank")
    if isinstance(rank, bool) or not isinstance(rank, int):
        raise ValueError("An assembly rank is a positive integer.")
    raw_joins = item.get("join_ids")
    raw_unplaced = item.get("unplaced_labels")
    raw_placements = item.get("placements")
    if not isinstance(raw_joins, list) or not isinstance(raw_unplaced, list):
        raise ValueError("An assembly row lists joins and unplaced fragments.")
    if not isinstance(raw_placements, list):
        raise ValueError("An assembly row lists placements.")
    assembly_id = item.get("assembly_id")
    if not isinstance(assembly_id, str):
        raise ValueError("An assembly row cites an id.")
    return AssemblyRow(
        rank=rank,
        assembly_id=_uuid(assembly_id),
        score=_number(item.get("score"), "score"),
        epistemic_class="hypothesis",
        channel="physical",
        hypothesis_type="assembly",
        producer="machine",
        join_ids=tuple(_uuid(value) for value in raw_joins if isinstance(value, str))
        if all(isinstance(value, str) for value in raw_joins)
        else _bad_ids(),
        unplaced_labels=tuple(raw_unplaced)
        if all(isinstance(value, str) for value in raw_unplaced)
        else _bad_labels(),
        placements=tuple(_placement(value) for value in raw_placements),
    )


def _placement(item: object) -> PagePlacement:
    if not isinstance(item, Mapping):
        raise ValueError("A placement is an object.")
    fragment_id = item.get("fragment_id")
    label = item.get("label")
    polygon = item.get("polygon")
    if not isinstance(fragment_id, str) or not isinstance(label, str):
        raise ValueError("A placement cites a fragment.")
    if not isinstance(polygon, list):
        raise ValueError("A placement polygon is a list of points.")
    return PagePlacement(
        fragment_id=_uuid(fragment_id),
        label=label,
        polygon=tuple(_point_pair(point) for point in polygon),
    )


def _physical_score(scores: Sequence[object]) -> float:
    from prw.provenance import Score

    found = [
        item
        for item in scores
        if isinstance(item, Score)
        and item.channel == "physical"
        and item.hypothesis_type == "assembly"
    ]
    if len(found) != 1:
        raise ValueError("An assembly has one physical score.")
    return float(found[0].value)


def _apply(point: Point, transform: RigidTransform) -> Point:
    cosine = math.cos(transform.rotation_radians)
    sine = math.sin(transform.rotation_radians)
    x_coord, y_coord = point
    return (
        cosine * x_coord - sine * y_coord + transform.translation_x,
        sine * x_coord + cosine * y_coord + transform.translation_y,
    )


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ValueError("An assembly view id is a UUID.") from exc


def _bad_ids() -> tuple[uuid.UUID, ...]:
    raise ValueError("An assembly row lists join ids.")


def _bad_labels() -> tuple[str, ...]:
    raise ValueError("An unplaced fragment has a label.")


def _point_pair(value: object) -> Point:
    if (
        not isinstance(value, list)
        or len(value) != 2
        or isinstance(value[0], bool)
        or isinstance(value[1], bool)
        or not isinstance(value[0], int | float)
        or not isinstance(value[1], int | float)
    ):
        raise ValueError("A polygon point is two numbers.")
    point = (float(value[0]), float(value[1]))
    _point(point)
    return point


def _contains(polygon: Sequence[Point], point: Point) -> bool:
    x_coord, y_coord = point
    inside = False
    previous = polygon[-1]
    for current in polygon:
        crosses = (current[1] > y_coord) != (previous[1] > y_coord)
        if crosses:
            edge = (
                (previous[0] - current[0])
                * (y_coord - current[1])
                / (previous[1] - current[1])
            )
            if x_coord < edge + current[0]:
                inside = not inside
        previous = current
    return inside


def _point(point: Point) -> None:
    if not math.isfinite(point[0]) or not math.isfinite(point[1]):
        raise ValueError("A polygon point is finite.")


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{label} is a number.")
    if not math.isfinite(float(value)):
        raise ValueError(f"{label} is a finite number.")
    return float(value)


def _range(lower: float, upper: float, label: str) -> None:
    if (
        isinstance(lower, bool)
        or isinstance(upper, bool)
        or not isinstance(lower, int | float)
        or not isinstance(upper, int | float)
        or not math.isfinite(float(lower))
        or not math.isfinite(float(upper))
        or float(lower) < 0
        or float(upper) < float(lower)
    ):
        raise ValueError(
            f"The {label} range is inclusive and is measured from the origin."
        )
