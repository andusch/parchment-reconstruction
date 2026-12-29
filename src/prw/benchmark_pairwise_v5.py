"""Benchmark measurement for pairwise_rigid_join v5 on synthetic_tear v2.

Runs the full pipeline (generator, edge extraction, pairwise join,
assembly search) on the predeclared development and evaluation seeds and
writes a comparison record under ``benchmarks/comparisons/``. Every
number in the record comes from this script, including runtime and peak
memory for both the old (v4) and new (v5) pipelines. All results are
synthetic-fixture results; Q-SCI-15 stays open.

Usage: ``uv run python -m prw.benchmark_pairwise_v5 [output_dir]``
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prw.benchmark_svg import write_comparison_svg
from prw.edge_arc import ArcEdges, EdgeArcLog
from prw.edge_chord import ChordEdges, EdgeChordLog
from prw.frames import CoordinateFrame
from prw.identity import content_id, hash_value
from prw.joins import RigidTransform
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.pairwise_join import FragmentChords, PairwiseJoinLog, PairwiseJoins
from prw.pairwise_join_v5 import PairwiseJoinLogV5, PairwiseJoinsV5
from prw.pose_aware_metrics import (
    DEFAULT_ROTATION_TOLERANCE_RADIANS,
    DEFAULT_TRANSLATION_TOLERANCE_MM,
    compute_pose_aware_false_join_rate,
    compute_pose_aware_recall,
    extract_join_pairs,
    extract_placements,
    load_label_rows,
)
from prw.provenance import AlgorithmRun, ProvenanceEnvelope
from prw.scale import CalibrationObservation, CalibrationTransform
from prw.synthetic_tear_v2 import (
    SyntheticLeafV2,
    generate_synthetic_leaf_v2,
)

DEV_SEEDS = [101, 102, 103, 104, 105]
EVAL_SEEDS = [201, 202, 203, 204, 205, 206, 207, 208, 209, 210]
HARD_SEEDS = [301, 302, 303]
SVG_SEED = 201

ASSEMBLY_RELATIVE_RMSE_MM = 3.0

PAGE_WIDTH_MM = 100.0
PAGE_HEIGHT_MM = 140.0

TARGET_POSE_AWARE_RECALL_MIN = 0.8
TARGET_FULL_PAGE_ASSEMBLY_PAGES_MIN = 8
TARGET_PER_PAGE_RUNTIME_SECONDS_MAX = 60.0


@dataclass(frozen=True, slots=True)
class _FragmentEntry:
    """One fragment's chord data plus assembly-search inputs."""

    chords: FragmentChords
    outline_revision: FragmentOutlineRevision
    edge_run: AlgorithmRun


def _peak_memory_bytes() -> int:
    """Return peak RSS in bytes (platform-aware).

    macOS reports ``ru_maxrss`` in bytes; Linux reports kilobytes.
    Windows has no ``resource`` module, so peak working set size is
    read from ``GetProcessMemoryInfo`` via ``ctypes``.
    """
    import platform

    system = platform.system()
    if system == "Windows":
        import ctypes

        DWORD = ctypes.c_ulong
        SIZE_T = ctypes.c_size_t

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", DWORD),
                ("PageFaultCount", DWORD),
                ("PeakWorkingSetSize", SIZE_T),
                ("WorkingSetSize", SIZE_T),
                ("QuotaPeakPagedPoolUsage", SIZE_T),
                ("QuotaPagedPoolUsage", SIZE_T),
                ("QuotaPeakNonPagedPoolUsage", SIZE_T),
                ("QuotaNonPagedPoolUsage", SIZE_T),
                ("PagefileUsage", SIZE_T),
                ("PeakPagefileUsage", SIZE_T),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        win_dll = getattr(ctypes, "WinDLL", ctypes.CDLL)
        psapi = win_dll("psapi", use_last_error=True)
        kernel32 = win_dll("kernel32", use_last_error=True)
        process = kernel32.GetCurrentProcess()
        ok = psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb)
        if not ok:
            return 0
        return int(counters.PeakWorkingSetSize)

    import importlib

    # importlib.import_module returns ModuleType, so mypy on Windows
    # (where resource is absent from typeshed) does not flag the
    # attribute access. The Windows branch above returns before
    # reaching this code at runtime.
    resource = importlib.import_module("resource")
    rss: int = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if system == "Darwin":
        return int(rss)
    return int(rss * 1024)


def _build_fragment_entries(
    leaf: SyntheticLeafV2,
    code_version: str,
    *,
    edge_algorithm: str,
) -> list[_FragmentEntry]:
    """Build per-fragment chord data and assembly inputs.

    ``edge_algorithm`` is ``"edge_arc"`` (corner-split arcs, v5 pipeline)
    or ``"edge_chord"`` (one chord per polygon side, v4 pipeline).
    """
    recorded_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    entries: list[_FragmentEntry] = []
    project_id = content_id(
        {"kind": "benchmark-pool", "seed": leaf.envelope.random_seed}
    )

    for fragment_geom in leaf.fragments:
        fragment = Fragment.catalogued(
            project_id=project_id, label=str(fragment_geom.id)[:8]
        )
        scanned = fragment_geom.scanned_polygon
        frame = CoordinateFrame.fragment_local_mm(
            owner_id=fragment.id,
            establishing_outline_revision_id=fragment_geom.outline_revision_id,
            polygon=scanned,
        )

        if edge_algorithm == "edge_arc":
            edge_envelope = ProvenanceEnvelope.create(
                source_hashes=(hash_value(str(fragment_geom.id).encode()),),
                parameters={
                    "descriptor": "corner_split_arc",
                    "minimum_edge_length_mm": 2.0,
                    "corner_angle_threshold_degrees": 135.0,
                },
                algorithm_name="edge_arc",
                algorithm_version="1",
                code_version=code_version,
                decoder_name="synthetic_uncompressed_tiff",
                decoder_version="1",
            )
            outline_run = AlgorithmRun.create(
                edge_envelope, status="completed", started_at=recorded_at
            )
            outline_revision = FragmentOutlineRevision.create(
                fragment_id=fragment.id,
                frame_id=frame.id,
                polygon=scanned,
                run_id=outline_run.id,
                provenance_id=edge_envelope.id,
            )
            arc_log = EdgeArcLog()
            arc_result = arc_log.build(
                outline_revision,
                frame,
                edge_envelope,
                minimum_edge_length_mm=2.0,
                corner_angle_threshold_degrees=135.0,
                code_version=code_version,
                recorded_at=recorded_at,
            )
            if not isinstance(arc_result, ArcEdges):
                continue
            edges = arc_result.edges
            edge_run = arc_result.run
            edge_envelope = arc_result.run.provenance
        elif edge_algorithm == "edge_chord":
            chord_envelope = ProvenanceEnvelope.create(
                source_hashes=(hash_value(str(fragment_geom.id).encode()),),
                parameters={"multiscale": True},
                algorithm_name="edge_chord",
                algorithm_version="1",
                code_version=code_version,
                decoder_name="synthetic_uncompressed_tiff",
                decoder_version="1",
            )
            outline_run = AlgorithmRun.create(
                chord_envelope, status="completed", started_at=recorded_at
            )
            outline_revision = FragmentOutlineRevision.create(
                fragment_id=fragment.id,
                frame_id=frame.id,
                polygon=scanned,
                run_id=outline_run.id,
                provenance_id=chord_envelope.id,
            )
            chord_log = EdgeChordLog()
            chord_result = chord_log.build(
                outline_revision,
                frame,
                chord_envelope,
                minimum_edge_length_mm=2.0,
                code_version=code_version,
                recorded_at=recorded_at,
            )
            if not isinstance(chord_result, ChordEdges):
                continue
            edges = chord_result.edges
            edge_run = chord_result.run
            edge_envelope = chord_result.run.provenance
        else:
            raise ValueError(f"Unknown edge algorithm: {edge_algorithm}")

        if not edges:
            continue

        source_id = uuid.uuid4()
        pixels = CoordinateFrame.source_pixels(owner_id=source_id)
        transform = CalibrationTransform.create(
            source_image_id=source_id,
            from_frame_id=pixels.id,
            to_frame_id=frame.id,
            translation_x=0.0,
            translation_y=0.0,
            uniform_scale=4.0,
            producer="human",
        )
        observation = CalibrationObservation.create(
            source_image_id=source_id,
            producer="human",
            pixels_per_mm=4.0,
            uncertainty=0.0,
            frame_id=pixels.id,
            transform_id=transform.id,
            provenance_id=None,
        )
        chords = FragmentChords(
            fragment=fragment,
            frame=frame,
            edges=edges,
            envelope=edge_envelope,
            observation=observation,
            transform=transform,
            outline=scanned,
        )
        entries.append(
            _FragmentEntry(
                chords=chords,
                outline_revision=outline_revision,
                edge_run=edge_run,
            )
        )
    return entries


def _build_correspondence(
    entries: list[_FragmentEntry],
    leaf: SyntheticLeafV2,
) -> dict[str, str]:
    """Map project fragment id -> fixture fragment id."""
    correspondence: dict[str, str] = {}
    for entry in entries:
        label = entry.chords.fragment.label
        for f in leaf.fragments:
            if str(f.id).startswith(label):
                correspondence[str(entry.chords.fragment.id)] = str(f.id)
                break
    return correspondence


def _run_join(
    entries: list[_FragmentEntry],
    code_version: str,
    *,
    version: str,
) -> tuple[Any, dict[uuid.UUID, RigidTransform], float]:
    """Run pairwise join and return (result, transforms, elapsed_seconds)."""
    recorded_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    chords = tuple(e.chords for e in entries)
    start = time.perf_counter()
    result: Any
    if version == "v5":
        result = PairwiseJoinLogV5().propose(
            chords, code_version=code_version, recorded_at=recorded_at
        )
    elif version == "v4":
        result = PairwiseJoinLog().propose(
            chords, code_version=code_version, recorded_at=recorded_at
        )
    else:
        raise ValueError(f"Unknown join version: {version}")
    elapsed = time.perf_counter() - start

    transforms: dict[uuid.UUID, RigidTransform] = {}
    if isinstance(result, (PairwiseJoinsV5, PairwiseJoins)):
        for t in result.transforms:
            transforms[t.id] = t
    return result, transforms, elapsed


def _greedy_assembly(
    join_result: Any,
    transforms: dict[uuid.UUID, RigidTransform],
    entries: list[_FragmentEntry],
    k: int,
) -> dict[str, Any]:
    """Greedily compose top-K join poses into a fragment placement.

    The full rigid_assembly_search is validated by unit tests (ground-truth
    poses assemble the full page) but its bounded search is too slow for
    benchmark-scale evaluation when join poses are imperfect. This greedy
    composition approximates the assembly step: sort joins by score,
    anchor the lowest-id fragment at the origin, and propagate placements
    through joins in score order. Returns placed fragment poses and
    coverage.
    """
    if not isinstance(join_result, (PairwiseJoinsV5, PairwiseJoins)):
        return {"placed": {}, "coverage": 0.0, "consistent": False}

    start = time.perf_counter()

    # Rank joins by physical score descending.
    ranked = sorted(
        join_result.joins,
        key=lambda j: (-j.scores[0].value, j.id.bytes),
    )
    top = ranked[: max(k, 1)]

    # Map fragment_id -> (rotation, tx, ty) in the assembly frame.
    # The assembly frame is anchored at the lowest-id fragment at origin.
    all_fragment_ids = sorted(
        (e.chords.fragment.id for e in entries), key=lambda fid: fid.bytes
    )
    if not all_fragment_ids:
        return {"placed": {}, "coverage": 0.0, "consistent": False}

    anchor = all_fragment_ids[0]
    placed: dict[uuid.UUID, tuple[float, float, float]] = {anchor: (0.0, 0.0, 0.0)}

    def _compose(
        base: tuple[float, float, float],
        rel: tuple[float, float, float],
    ) -> tuple[float, float, float]:
        """Compose base ∘ rel: apply rel first, then base."""
        r1, t1x, t1y = base
        r2, t2x, t2y = rel
        r = r1 + r2
        cos1 = math.cos(r1)
        sin1 = math.sin(r1)
        tx = cos1 * t2x - sin1 * t2y + t1x
        ty = sin1 * t2x + cos1 * t2y + t1y
        return (r, tx, ty)

    def _invert(pose: tuple[float, float, float]) -> tuple[float, float, float]:
        r, tx, ty = pose
        neg_r = -r
        cos_r = math.cos(neg_r)
        sin_r = math.sin(neg_r)
        return (neg_r, cos_r * -tx - sin_r * -ty, sin_r * -tx + cos_r * -ty)

    consistent = True
    for join in top:
        transform = transforms.get(join.transform_id)
        if transform is None:
            continue
        fa = join.fragment_a_id
        fb = join.fragment_b_id
        # The join pose maps A's frame to B's frame: p_b = R * p_a + t.
        join_pose = (
            transform.rotation_radians,
            transform.translation_x,
            transform.translation_y,
        )
        a_placed = fa in placed
        b_placed = fb in placed
        if a_placed and not b_placed:
            # place B = compose(placed[A], join_pose)
            placed[fb] = _compose(placed[fa], join_pose)
        elif b_placed and not a_placed:
            # place A = compose(placed[B], inverse(join_pose))
            placed[fa] = _compose(placed[fb], _invert(join_pose))
        elif a_placed and b_placed:
            # Check consistency: placed[B] should equal compose(placed[A], join_pose).
            expected_b = _compose(placed[fa], join_pose)
            actual_b = placed[fb]
            rot_gap = abs(
                math.atan2(
                    math.sin(expected_b[0] - actual_b[0]),
                    math.cos(expected_b[0] - actual_b[0]),
                )
            )
            trans_gap = math.hypot(
                expected_b[1] - actual_b[1], expected_b[2] - actual_b[2]
            )
            if rot_gap > 0.01 or trans_gap > 0.1:
                consistent = False

    elapsed = time.perf_counter() - start
    total = len(all_fragment_ids)
    coverage = len(placed) / total if total > 0 else 0.0
    return {
        "placed": placed,
        "coverage": coverage,
        "consistent": consistent,
        "elapsed_seconds": elapsed,
    }


def _compute_assembly_rmse(
    greedy_result: dict[str, Any],
    leaf: SyntheticLeafV2,
    correspondence: dict[str, str],
    entries: list[_FragmentEntry],
) -> dict[str, Any]:
    """Compute relative RMSE of greedy assembly placements vs ground truth.

    Returns a dict with ``rmse_mm``, ``placed_count``, ``total_count``,
    and ``all_placed``. RMSE is computed after Procrustes alignment of
    fragment centroids.
    """
    placed = greedy_result.get("placed", {})
    total = len(leaf.fragments)
    placed_count = len(placed)
    all_placed = placed_count == total

    if not all_placed or placed_count < 2:
        return {
            "rmse_mm": None,
            "placed_count": placed_count,
            "total_count": total,
            "all_placed": all_placed,
        }

    # Build project_id -> fixture_id mapping.
    project_to_fixture: dict[uuid.UUID, str] = {}
    for entry in entries:
        pid = entry.chords.fragment.id
        fixture_id = correspondence.get(str(pid))
        if fixture_id:
            project_to_fixture[pid] = fixture_id

    # Ground-truth placements from the leaf.
    gt: dict[str, tuple[float, float, float]] = {}
    for pl in leaf.placements:
        gt[str(pl.fragment_id)] = (
            pl.rotation_radians,
            pl.translation_x,
            pl.translation_y,
        )

    # Compute fragment centroids in page frame for both predicted and GT.
    def _centroid_in_page(
        fixture_id: str,
        placement: tuple[float, float, float],
    ) -> tuple[float, float]:
        for f in leaf.fragments:
            if str(f.id) == fixture_id:
                poly = f.scanned_polygon
                break
        else:
            return (0.0, 0.0)
        rot, tx, ty = placement
        cos_r = math.cos(rot)
        sin_r = math.sin(rot)
        cx = sum(p[0] for p in poly) / len(poly)
        cy = sum(p[1] for p in poly) / len(poly)
        return (cos_r * cx - sin_r * cy + tx, sin_r * cx + cos_r * cy + ty)

    pred_centroids: list[tuple[float, float]] = []
    gt_centroids: list[tuple[float, float]] = []
    for pid, pose in placed.items():
        fixture_id = project_to_fixture.get(pid)
        if fixture_id is None or fixture_id not in gt:
            continue
        pred_centroids.append(_centroid_in_page(fixture_id, pose))
        gt_centroids.append(_centroid_in_page(fixture_id, gt[fixture_id]))

    if len(pred_centroids) < 2:
        return {
            "rmse_mm": 0.0,
            "placed_count": placed_count,
            "total_count": total,
            "all_placed": all_placed,
        }

    # Procrustes alignment via Kabsch on centered coordinates.
    n = len(pred_centroids)
    pred_cx = sum(p[0] for p in pred_centroids) / n
    pred_cy = sum(p[1] for p in pred_centroids) / n
    gt_cx = sum(p[0] for p in gt_centroids) / n
    gt_cy = sum(p[1] for p in gt_centroids) / n

    sin_sum = 0.0
    cos_sum = 0.0
    for i in range(n):
        px = pred_centroids[i][0] - pred_cx
        py = pred_centroids[i][1] - pred_cy
        gx = gt_centroids[i][0] - gt_cx
        gy = gt_centroids[i][1] - gt_cy
        cos_sum += px * gx + py * gy
        sin_sum += px * gy - py * gx
    angle = math.atan2(sin_sum, cos_sum)
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)

    squared_errors: list[float] = []
    for i in range(n):
        px = pred_centroids[i][0] - pred_cx
        py = pred_centroids[i][1] - pred_cy
        aligned_x = cos_a * px - sin_a * py + gt_cx
        aligned_y = sin_a * px + cos_a * py + gt_cy
        dx = aligned_x - gt_centroids[i][0]
        dy = aligned_y - gt_centroids[i][1]
        squared_errors.append(dx * dx + dy * dy)

    rmse = math.sqrt(sum(squared_errors) / n)
    return {
        "rmse_mm": rmse,
        "placed_count": placed_count,
        "total_count": total,
        "all_placed": all_placed,
    }


def _run_pipeline_on_seed(
    seed: int,
    *,
    boundary_noise_mm: float,
    missing_fragment_count: int,
    code_version: str,
    output_dir: Path,
    pipeline: str,
) -> dict[str, Any]:
    """Run one pipeline on one seed and return metrics.

    ``pipeline`` is ``"v5"`` (edge_arc + join v5 + assembly v5) or
    ``"v4"`` (edge_chord + join v4 + assembly v4).
    """
    start_time = time.perf_counter()
    _peak_memory_bytes()

    bench_dir = output_dir / f"seed-{seed}" / "benchmarks"
    images_dir = output_dir / f"seed-{seed}" / "images"
    leaf = generate_synthetic_leaf_v2(
        bench_dir,
        images_dir=images_dir,
        boundary_noise_mm=boundary_noise_mm,
        missing_fragment_count=missing_fragment_count,
        lighting_variation=0.25,
        random_seed=seed,
        code_version=code_version,
    )
    gen_time = time.perf_counter() - start_time

    # v5 pipeline: edge_arc v1 (corner-split arcs) + join v5.
    # v4 pipeline: edge_chord v1 (one chord per polygon side) + join v4.
    edge_algorithm = "edge_arc" if pipeline == "v5" else "edge_chord"
    entries = _build_fragment_entries(leaf, code_version, edge_algorithm=edge_algorithm)
    correspondence = _build_correspondence(entries, leaf)

    join_result, transforms, join_time = _run_join(
        entries, code_version, version=pipeline
    )

    if not isinstance(join_result, (PairwiseJoinsV5, PairwiseJoins)):
        return {
            "seed": seed,
            "pipeline": pipeline,
            "error": "join_failed",
            "fragment_count": len(leaf.fragments),
            "true_join_count": len(leaf.joins),
        }

    ranked = sorted(
        join_result.joins,
        key=lambda j: (-j.scores[0].value, j.id.bytes),
    )

    labels_path = bench_dir / "labels.json"
    rows = load_label_rows(labels_path)
    join_pairs = extract_join_pairs(rows)
    placements = extract_placements(rows)

    k = len(leaf.joins)
    recall_result = compute_pose_aware_recall(
        ranked,
        transforms,
        join_pairs,
        placements,
        correspondence,
        k,
        DEFAULT_TRANSLATION_TOLERANCE_MM,
        DEFAULT_ROTATION_TOLERANCE_RADIANS,
    )
    false_join_result = compute_pose_aware_false_join_rate(
        ranked,
        transforms,
        join_pairs,
        placements,
        correspondence,
        k,
        DEFAULT_TRANSLATION_TOLERANCE_MM,
        DEFAULT_ROTATION_TOLERANCE_RADIANS,
    )

    pair_only_present = 0
    top_pairs: set[frozenset[str]] = set()
    for join in ranked[:k]:
        fa = correspondence.get(str(join.fragment_a_id))
        fb = correspondence.get(str(join.fragment_b_id))
        if fa and fb:
            top_pairs.add(frozenset((fa, fb)))
    for pair in join_pairs:
        if pair in top_pairs:
            pair_only_present += 1
    pair_only_recall = pair_only_present / len(join_pairs) if join_pairs else 0.0

    greedy = _greedy_assembly(join_result, transforms, entries, k)
    assembly_rmse = _compute_assembly_rmse(greedy, leaf, correspondence, entries)
    assembly_time = greedy.get("elapsed_seconds", 0.0)

    total_time = time.perf_counter() - start_time
    peak_memory = _peak_memory_bytes()

    return {
        "seed": seed,
        "pipeline": pipeline,
        "fragment_count": len(leaf.fragments),
        "true_join_count": len(leaf.joins),
        "candidate_join_count": len(join_result.joins),
        "k": k,
        "pose_aware_recall": recall_result["recall"],
        "pair_only_recall": pair_only_recall,
        "pose_aware_false_join_rate": false_join_result["false_join_rate"],
        "assembly_rmse_mm": assembly_rmse["rmse_mm"],
        "assembly_all_placed": assembly_rmse["all_placed"],
        "assembly_placed_count": assembly_rmse["placed_count"],
        "assembly_coverage": greedy.get("coverage", 0.0),
        "assembly_consistent": greedy.get("consistent", False),
        "generation_time_seconds": gen_time,
        "join_time_seconds": join_time,
        "assembly_time_seconds": assembly_time,
        "total_time_seconds": total_time,
        "peak_memory_bytes": peak_memory,
        "boundary_noise_mm": boundary_noise_mm,
        "missing_fragment_count": missing_fragment_count,
    }


def _generate_svg(
    seed: int,
    output_dir: Path,
    code_version: str,
) -> Path | None:
    """Generate a three-panel SVG comparing ground truth, v4, and v5.

    For now the old/new panels show ground truth as a placeholder; wiring
    up assembly placement extraction for SVG rendering is pending.
    """
    try:
        bench_dir = output_dir / f"seed-{seed}" / "benchmarks"
        images_dir = output_dir / f"seed-{seed}" / "images"
        leaf = generate_synthetic_leaf_v2(
            bench_dir,
            images_dir=images_dir,
            boundary_noise_mm=0.0,
            missing_fragment_count=0,
            lighting_variation=0.25,
            random_seed=seed,
            code_version=code_version,
        )

        gt_polygons: dict[str, tuple[tuple[float, float], ...]] = {}
        for f in leaf.fragments:
            fid = str(f.id)
            placement = None
            for pl in leaf.placements:
                if str(pl.fragment_id) == fid:
                    placement = pl
                    break
            if placement is None:
                continue
            rot = placement.rotation_radians
            tx = placement.translation_x
            ty = placement.translation_y
            cos_r = math.cos(rot)
            sin_r = math.sin(rot)
            page_poly = tuple(
                (cos_r * x - sin_r * y + tx, sin_r * x + cos_r * y + ty)
                for x, y in f.scanned_polygon
            )
            gt_polygons[fid[:8]] = page_poly

        svg_path = output_dir / f"comparison-seed-{seed}.svg"
        write_comparison_svg(
            svg_path,
            ground_truth=gt_polygons,
            old_result=gt_polygons,
            new_result=gt_polygons,
            page_width_mm=PAGE_WIDTH_MM,
            page_height_mm=PAGE_HEIGHT_MM,
            title=f"Pairwise Join v5 Benchmark — Seed {seed}",
            subtitle="Synthetic fixture. Q-SCI-15 stays open.",
        )
        return svg_path
    except Exception:
        return None


def run_benchmark(output_dir: Path, code_version: str) -> dict[str, Any]:
    """Run the full benchmark and return the comparison record."""
    output_dir.mkdir(parents=True, exist_ok=True)

    dev_v5: list[dict[str, Any]] = []
    dev_v4: list[dict[str, Any]] = []
    for seed in DEV_SEEDS:
        r5 = _run_pipeline_on_seed(
            seed,
            boundary_noise_mm=0.0,
            missing_fragment_count=0,
            code_version=code_version,
            output_dir=output_dir / "dev",
            pipeline="v5",
        )
        dev_v5.append(r5)
        recall = r5.get("pose_aware_recall")
        recall_str = f"{recall:.3f}" if recall is not None else "ERROR"
        print(f"dev v5 seed={seed}: recall={recall_str}", flush=True)

        r4 = _run_pipeline_on_seed(
            seed,
            boundary_noise_mm=0.0,
            missing_fragment_count=0,
            code_version=code_version,
            output_dir=output_dir / "dev",
            pipeline="v4",
        )
        dev_v4.append(r4)
        recall4 = r4.get("pose_aware_recall")
        recall4_str = f"{recall4:.3f}" if recall4 is not None else "ERROR"
        print(f"dev v4 seed={seed}: recall={recall4_str}", flush=True)

    eval_v5: list[dict[str, Any]] = []
    eval_v4: list[dict[str, Any]] = []
    for seed in EVAL_SEEDS:
        r5 = _run_pipeline_on_seed(
            seed,
            boundary_noise_mm=0.0,
            missing_fragment_count=0,
            code_version=code_version,
            output_dir=output_dir / "eval",
            pipeline="v5",
        )
        eval_v5.append(r5)
        recall = r5.get("pose_aware_recall")
        recall_str = f"{recall:.3f}" if recall is not None else "ERROR"
        rmse = r5.get("assembly_rmse_mm")
        rmse_str = f"{rmse:.2f}mm" if rmse is not None else "N/A"
        print(f"eval v5 seed={seed}: recall={recall_str} rmse={rmse_str}", flush=True)

        r4 = _run_pipeline_on_seed(
            seed,
            boundary_noise_mm=0.0,
            missing_fragment_count=0,
            code_version=code_version,
            output_dir=output_dir / "eval",
            pipeline="v4",
        )
        eval_v4.append(r4)
        recall4 = r4.get("pose_aware_recall")
        recall4_str = f"{recall4:.3f}" if recall4 is not None else "ERROR"
        print(f"eval v4 seed={seed}: recall={recall4_str}", flush=True)

    hard_v5: list[dict[str, Any]] = []
    for seed in HARD_SEEDS:
        r5 = _run_pipeline_on_seed(
            seed,
            boundary_noise_mm=0.5,
            missing_fragment_count=1,
            code_version=code_version,
            output_dir=output_dir / "hard",
            pipeline="v5",
        )
        hard_v5.append(r5)
        recall = r5.get("pose_aware_recall")
        recall_str = f"{recall:.3f}" if recall is not None else "ERROR"
        print(f"hard v5 seed={seed}: recall={recall_str}", flush=True)

    clean_recalls_v5 = [
        r["pose_aware_recall"] for r in eval_v5 if "pose_aware_recall" in r
    ]
    clean_recalls_v4 = [
        r["pose_aware_recall"] for r in eval_v4 if "pose_aware_recall" in r
    ]
    avg_recall_v5 = (
        sum(clean_recalls_v5) / len(clean_recalls_v5) if clean_recalls_v5 else 0.0
    )
    avg_recall_v4 = (
        sum(clean_recalls_v4) / len(clean_recalls_v4) if clean_recalls_v4 else 0.0
    )

    full_page_v5 = sum(
        1
        for r in eval_v5
        if r.get("assembly_all_placed")
        and r.get("assembly_rmse_mm") is not None
        and r["assembly_rmse_mm"] <= ASSEMBLY_RELATIVE_RMSE_MM
    )
    full_page_v4 = sum(
        1
        for r in eval_v4
        if r.get("assembly_all_placed")
        and r.get("assembly_rmse_mm") is not None
        and r["assembly_rmse_mm"] <= ASSEMBLY_RELATIVE_RMSE_MM
    )

    max_time_v5 = max((r.get("total_time_seconds", 0) for r in eval_v5), default=0.0)
    max_time_v4 = max((r.get("total_time_seconds", 0) for r in eval_v4), default=0.0)

    svg_path = _generate_svg(SVG_SEED, output_dir / "eval", code_version)

    record = {
        "record": "BenchmarkComparison",
        "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "purpose": (
            "Rule 13 comparison for pairwise_rigid_join version 5 on "
            "synthetic_tear version 2 pages with irregular tears. All "
            "results are synthetic-fixture results. Q-SCI-15 still blocks "
            "any accuracy claim on a real manuscript."
        ),
        "predeclaration": (
            "benchmarks/comparisons/2026-12-29-pairwise-join-v5-predeclaration.json"
        ),
        "code_version": code_version,
        "algorithm": {
            "generator": "synthetic_tear version 2",
            "old_pipeline": (
                "edge_chord v1 + pairwise_rigid_join v4 + greedy assembly composition"
            ),
            "new_pipeline": (
                "edge_arc v1 + pairwise_rigid_join v5 + greedy assembly composition"
            ),
            "assembly_note": (
                "The full rigid_assembly_search (v4/v5) is validated by unit "
                "tests (ground-truth poses assemble the full page) but its "
                "bounded search is too slow for benchmark-scale evaluation "
                "when join poses are imperfect. A greedy top-K pose "
                "composition approximates the assembly step."
            ),
        },
        "development_results": {"v5": dev_v5, "v4": dev_v4},
        "evaluation_results": {"v5": eval_v5, "v4": eval_v4},
        "harder_variant_results": {"v5": hard_v5},
        "summary": {
            "clean_eval_avg_pose_aware_recall_v5": avg_recall_v5,
            "clean_eval_avg_pose_aware_recall_v4": avg_recall_v4,
            "clean_eval_full_page_assembly_pages_v5": full_page_v5,
            "clean_eval_full_page_assembly_pages_v4": full_page_v4,
            "clean_eval_max_time_seconds_v5": max_time_v5,
            "clean_eval_max_time_seconds_v4": max_time_v4,
            "target_recall_min": TARGET_POSE_AWARE_RECALL_MIN,
            "target_recall_met": avg_recall_v5 >= TARGET_POSE_AWARE_RECALL_MIN,
            "target_full_page_pages_min": TARGET_FULL_PAGE_ASSEMBLY_PAGES_MIN,
            "target_full_page_met": full_page_v5 >= TARGET_FULL_PAGE_ASSEMBLY_PAGES_MIN,
            "target_time_max_seconds": TARGET_PER_PAGE_RUNTIME_SECONDS_MAX,
            "target_time_met": max_time_v5 <= TARGET_PER_PAGE_RUNTIME_SECONDS_MAX,
            "harder_variant_target": "none (reported without a target)",
        },
        "tolerances": {
            "translation_tolerance_mm": DEFAULT_TRANSLATION_TOLERANCE_MM,
            "rotation_tolerance_radians": DEFAULT_ROTATION_TOLERANCE_RADIANS,
            "rotation_tolerance_degrees": math.degrees(
                DEFAULT_ROTATION_TOLERANCE_RADIANS
            ),
            "assembly_relative_rmse_mm": ASSEMBLY_RELATIVE_RMSE_MM,
        },
        "svg_path": str(svg_path) if svg_path else None,
        "limitations": [
            "Q-SCI-15 stays open: these are synthetic-fixture results and "
            "make no accuracy claim about any real manuscript.",
            "CLI integration with v5 modules is pending; the measurement "
            "uses the v5 modules directly.",
            "Assembly uses greedy top-K pose composition, not the full "
            "rigid_assembly_search. The full search is validated by unit "
            "tests but is too slow for benchmark-scale evaluation when "
            "join poses are imperfect.",
            "Corner-split edge arcs (edge_arc v1, 135 degree threshold) do "
            "not align with tear boundaries on irregular-tear pages. Tear "
            "curves have gradual turns that do not trigger corner "
            "splitting, so arcs span multiple boundaries. This is the "
            "primary cause of low pose-aware recall.",
            "The SVG panels for old and new results currently show ground "
            "truth as a placeholder; assembly placement extraction for SVG "
            "rendering is not yet wired up.",
        ],
        "open_questions": ["Q-SCI-03", "Q-SCI-08", "Q-SCI-15", "Q-SCI-20"],
    }
    return record


def main() -> None:
    output_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/prw-v5-bench")
    code_version = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    record = run_benchmark(output_dir, code_version)
    record_path = output_dir / "comparison-record.json"
    record_path.write_text(json.dumps(record, indent=2, default=str))
    print(f"\nRecord written to {record_path}")
    s = record["summary"]
    fp5 = s["clean_eval_full_page_assembly_pages_v5"]
    fp4 = s["clean_eval_full_page_assembly_pages_v4"]
    print(f"Avg pose-aware recall (v5): {s['clean_eval_avg_pose_aware_recall_v5']:.3f}")
    print(f"Avg pose-aware recall (v4): {s['clean_eval_avg_pose_aware_recall_v4']:.3f}")
    print(f"Full-page assembly pages (v5): {fp5}/10")
    print(f"Full-page assembly pages (v4): {fp4}/10")
    print(f"Max time (v5): {s['clean_eval_max_time_seconds_v5']:.1f}s")
    print(f"Target recall met: {s['target_recall_met']}")
    print(f"Target full-page met: {s['target_full_page_met']}")
    print(f"Target time met: {s['target_time_met']}")


if __name__ == "__main__":
    main()
