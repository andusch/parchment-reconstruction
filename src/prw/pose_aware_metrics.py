"""Pose-aware join recall and false-join rate for synthetic benchmarks.

Extends the pair-only metrics in ``prw.join_recall`` and
``prw.false_join_rate`` with a pose check. A join counts as correct only
when the unordered fragment pair matches a frozen ``kind: join`` row AND
the predicted relative pose is within the predeclared tolerance of the
ground-truth relative pose computed from the frozen ``kind: placement``
rows.

The ground-truth relative pose maps fragment A's scanned local frame onto
fragment B's scanned local frame. Given placement labels
``(rot_a, t_a)`` and ``(rot_b, t_b)`` where
``page = R(rot) * local + t``:

    p_b = R(rot_a - rot_b) * p_a + R(-rot_b) * (t_a - t_b)

so the ground-truth join rotation is ``rot_a - rot_b`` and the
translation is ``R(-rot_b) * (t_a - t_b)``.

These are evaluation-only bench tools. Solver code paths never read this
module. All results are synthetic-fixture results; Q-SCI-15 stays open.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from prw.joins import JoinHypothesis, RigidTransform

DEFAULT_TRANSLATION_TOLERANCE_MM = 3.0
DEFAULT_ROTATION_TOLERANCE_RADIANS = math.radians(5.0)

type Point = tuple[float, float]
type Pose = tuple[float, float, float]  # (rotation, tx, ty)


def _wrap(radians: float) -> float:
    return math.atan2(math.sin(radians), math.cos(radians))


def ground_truth_relative_pose(
    placement_a: Mapping[str, float],
    placement_b: Mapping[str, float],
) -> Pose:
    """Compute the ground-truth join pose from two placement labels.

    ``placement_a`` and ``placement_b`` are mappings with keys
    ``rotation_radians``, ``translation_x``, ``translation_y`` from frozen
    ``kind: placement`` rows. Returns ``(rotation, tx, ty)`` mapping A's
    scanned local frame onto B's scanned local frame.
    """
    rot_a = placement_a["rotation_radians"]
    rot_b = placement_b["rotation_radians"]
    t_ax = placement_a["translation_x"]
    t_ay = placement_a["translation_y"]
    t_bx = placement_b["translation_x"]
    t_by = placement_b["translation_y"]
    rotation = _wrap(rot_a - rot_b)
    cos_b = math.cos(-rot_b)
    sin_b = math.sin(-rot_b)
    dx = t_ax - t_bx
    dy = t_ay - t_by
    tx = cos_b * dx - sin_b * dy
    ty = sin_b * dx + cos_b * dy
    return (rotation, tx, ty)


def pose_within_tolerance(
    predicted: Pose,
    reference: Pose,
    translation_tolerance_mm: float = DEFAULT_TRANSLATION_TOLERANCE_MM,
    rotation_tolerance_radians: float = DEFAULT_ROTATION_TOLERANCE_RADIANS,
) -> bool:
    """Return True when the predicted pose is within tolerance of reference."""
    rot_gap = abs(_wrap(predicted[0] - reference[0]))
    trans_gap = math.hypot(predicted[1] - reference[1], predicted[2] - reference[2])
    return (
        rot_gap <= rotation_tolerance_radians and trans_gap <= translation_tolerance_mm
    )


def pose_error(
    predicted: Pose,
    reference: Pose,
) -> tuple[float, float]:
    """Return ``(rotation_error_radians, translation_error_mm)``."""
    rot_gap = abs(_wrap(predicted[0] - reference[0]))
    trans_gap = math.hypot(predicted[1] - reference[1], predicted[2] - reference[2])
    return (rot_gap, trans_gap)


def load_label_rows(labels_path: Path) -> list[dict[str, Any]]:
    """Load BenchmarkLabel rows from a labels.json file."""
    loaded = json.loads(labels_path.read_bytes())
    if not isinstance(loaded, list):
        raise ValueError("A label file lists BenchmarkLabel rows.")
    return [row for row in loaded if isinstance(row, dict)]


def extract_join_pairs(rows: Sequence[Mapping[str, Any]]) -> set[frozenset[str]]:
    """Extract unordered fragment-id pairs from kind: join rows."""
    pairs: set[frozenset[str]] = set()
    for row in rows:
        if row.get("kind") != "join":
            continue
        raw_ids = row.get("fragment_ids")
        if isinstance(raw_ids, list) and len(raw_ids) == 2:
            pairs.add(frozenset((str(raw_ids[0]), str(raw_ids[1]))))
    return pairs


def extract_placements(
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, float]]:
    """Extract placement labels keyed by fragment id string."""
    placements: dict[str, dict[str, float]] = {}
    for row in rows:
        if row.get("kind") != "placement":
            continue
        fragment_id = row.get("fragment_id")
        if not isinstance(fragment_id, str):
            continue
        placements[fragment_id] = {
            "rotation_radians": float(row["rotation_radians"]),
            "translation_x": float(row["translation_x"]),
            "translation_y": float(row["translation_y"]),
        }
    return placements


def compute_pose_aware_recall(
    ranked_joins: Sequence[JoinHypothesis],
    transforms: Mapping[uuid.UUID, RigidTransform],
    join_pairs: set[frozenset[str]],
    placements: Mapping[str, Mapping[str, float]],
    correspondence: Mapping[str, str],
    k: int,
    translation_tolerance_mm: float = DEFAULT_TRANSLATION_TOLERANCE_MM,
    rotation_tolerance_radians: float = DEFAULT_ROTATION_TOLERANCE_RADIANS,
) -> dict[str, Any]:
    """Compute pose-aware recall at K.

    A known join counts as present only when a top-K hypothesis matches
    the fragment pair AND its pose is within tolerance of the
    ground-truth relative pose. Returns a dict with the recall value and
    per-join detail.
    """
    top = ranked_joins[:k]
    # Build a lookup of predicted poses by fixture fragment pair.
    predicted_by_pair: dict[frozenset[str], list[Pose]] = {}
    for join in top:
        fixture_a = correspondence.get(str(join.fragment_a_id))
        fixture_b = correspondence.get(str(join.fragment_b_id))
        if fixture_a is None or fixture_b is None:
            continue
        pair = frozenset((fixture_a, fixture_b))
        transform = transforms.get(join.transform_id)
        if transform is None:
            continue
        pose = (
            transform.rotation_radians,
            transform.translation_x,
            transform.translation_y,
        )
        predicted_by_pair.setdefault(pair, []).append(pose)

    detail: list[dict[str, Any]] = []
    present_count = 0
    for pair in sorted(join_pairs, key=lambda p: sorted(p)):
        pair_list = sorted(pair)
        entry: dict[str, Any] = {"fragment_ids": pair_list}
        if pair not in predicted_by_pair:
            entry["status"] = "absent"
            entry["reason"] = "pair_not_in_top_k"
            detail.append(entry)
            continue
        # Check if any predicted pose for this pair is within tolerance.
        fixture_a, fixture_b = pair_list[0], pair_list[1]
        place_a = placements.get(fixture_a)
        place_b = placements.get(fixture_b)
        if place_a is None or place_b is None:
            entry["status"] = "absent"
            entry["reason"] = "missing_placement_label"
            detail.append(entry)
            continue
        gt_pose = ground_truth_relative_pose(place_a, place_b)
        # Also try the reverse direction (B -> A).
        gt_pose_reverse = ground_truth_relative_pose(place_b, place_a)
        best_error: tuple[float, float] | None = None
        for predicted in predicted_by_pair[pair]:
            rot_err, trans_err = pose_error(predicted, gt_pose)
            rev_rot_err, rev_trans_err = pose_error(predicted, gt_pose_reverse)
            if best_error is None or (rot_err + trans_err) < (
                best_error[0] + best_error[1]
            ):
                best_error = (rot_err, trans_err)
            if best_error is None or (rev_rot_err + rev_trans_err) < (
                best_error[0] + best_error[1]
            ):
                best_error = (rev_rot_err, rev_trans_err)
        assert best_error is not None
        rot_ok = best_error[0] <= rotation_tolerance_radians
        trans_ok = best_error[1] <= translation_tolerance_mm
        if rot_ok and trans_ok:
            entry["status"] = "present"
            entry["rotation_error_radians"] = best_error[0]
            entry["translation_error_mm"] = best_error[1]
            present_count += 1
        else:
            entry["status"] = "absent"
            entry["reason"] = "pose_out_of_tolerance"
            entry["rotation_error_radians"] = best_error[0]
            entry["translation_error_mm"] = best_error[1]
        detail.append(entry)

    total = len(join_pairs)
    return {
        "recall": present_count / total if total > 0 else 0.0,
        "present_count": present_count,
        "total_joins": total,
        "k": k,
        "translation_tolerance_mm": translation_tolerance_mm,
        "rotation_tolerance_radians": rotation_tolerance_radians,
        "detail": detail,
    }


def compute_pose_aware_false_join_rate(
    ranked_joins: Sequence[JoinHypothesis],
    transforms: Mapping[uuid.UUID, RigidTransform],
    join_pairs: set[frozenset[str]],
    placements: Mapping[str, Mapping[str, float]],
    correspondence: Mapping[str, str],
    k: int,
    translation_tolerance_mm: float = DEFAULT_TRANSLATION_TOLERANCE_MM,
    rotation_tolerance_radians: float = DEFAULT_ROTATION_TOLERANCE_RADIANS,
) -> dict[str, Any]:
    """Compute pose-aware false-join rate at K.

    A top-K hypothesis counts as a false join when its fragment pair is
    not a frozen join, OR its pair matches but the pose is out of
    tolerance. Returns a dict with the rate and per-join detail.
    """
    top = ranked_joins[:k]
    denominator = len(top)
    if denominator == 0:
        return {
            "false_join_rate": None,
            "false_count": 0,
            "denominator": 0,
            "k": k,
            "detail": [],
        }

    detail: list[dict[str, Any]] = []
    false_count = 0
    for rank, join in enumerate(top, start=1):
        fixture_a = correspondence.get(str(join.fragment_a_id))
        fixture_b = correspondence.get(str(join.fragment_b_id))
        entry: dict[str, Any] = {
            "rank": rank,
            "join_id": str(join.id),
        }
        if fixture_a is None or fixture_b is None:
            entry["status"] = "no_correspondence"
            false_count += 1
            detail.append(entry)
            continue
        pair = frozenset((fixture_a, fixture_b))
        entry["fixture_fragment_ids"] = sorted(pair)
        if pair not in join_pairs:
            entry["status"] = "not_frozen_join"
            false_count += 1
            detail.append(entry)
            continue
        # Pair matches a frozen join; check the pose.
        transform = transforms.get(join.transform_id)
        if transform is None:
            entry["status"] = "missing_transform"
            false_count += 1
            detail.append(entry)
            continue
        pair_list = sorted(pair)
        place_a = placements.get(pair_list[0])
        place_b = placements.get(pair_list[1])
        if place_a is None or place_b is None:
            entry["status"] = "missing_placement_label"
            false_count += 1
            detail.append(entry)
            continue
        predicted = (
            transform.rotation_radians,
            transform.translation_x,
            transform.translation_y,
        )
        gt_pose = ground_truth_relative_pose(place_a, place_b)
        gt_pose_reverse = ground_truth_relative_pose(place_b, place_a)
        rot_err, trans_err = pose_error(predicted, gt_pose)
        rev_rot_err, rev_trans_err = pose_error(predicted, gt_pose_reverse)
        best_rot = min(rot_err, rev_rot_err)
        best_trans = min(trans_err, rev_trans_err)
        entry["rotation_error_radians"] = best_rot
        entry["translation_error_mm"] = best_trans
        if (
            best_rot <= rotation_tolerance_radians
            and best_trans <= translation_tolerance_mm
        ):
            entry["status"] = "frozen_join_pose_ok"
        else:
            entry["status"] = "frozen_join_pose_out_of_tolerance"
            false_count += 1
        detail.append(entry)

    return {
        "false_join_rate": false_count / denominator,
        "false_count": false_count,
        "denominator": denominator,
        "k": k,
        "translation_tolerance_mm": translation_tolerance_mm,
        "rotation_tolerance_radians": rotation_tolerance_radians,
        "detail": detail,
    }
