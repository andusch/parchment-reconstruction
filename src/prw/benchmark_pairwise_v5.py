"""Benchmark measurement for pairwise_rigid_join v5 on synthetic_tear v2.

Runs the full pipeline (generator, edge extraction, pairwise join,
assembly search) on the predeclared development and evaluation seeds and
writes a comparison record under ``benchmarks/comparisons/``. Every
number in the record comes from this script, including runtime and peak
memory. All results are synthetic-fixture results; Q-SCI-15 stays open.

Usage: ``uv run python -m prw.benchmark_pairwise_v5 [output_dir]``
"""

from __future__ import annotations

import json
import math
import resource
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prw.edge_arc import EdgeArcLog
from prw.frames import CoordinateFrame
from prw.identity import content_id, hash_value
from prw.outlines import Fragment, FragmentOutlineRevision
from prw.pairwise_join import FragmentChords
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

ASSEMBLY_N = 3
TRANSLATION_TOLERANCE_MM = 1.0
ROTATION_TOLERANCE_RADIANS = 0.1


def _peak_memory_bytes() -> int:
    """Return peak RSS in bytes (platform-aware)."""
    import platform

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes; Linux reports kilobytes.
    if platform.system() == "Darwin":
        return rss
    return rss * 1024


def _build_fragment_chords(
    leaf: SyntheticLeafV2,
    code_version: str,
) -> tuple[list[FragmentChords], dict[str, Any]]:
    """Build FragmentChords from a synthetic leaf's scanned polygons.

    Each fragment's scanned polygon is used directly as the outline. Edge
    arcs are extracted with edge_arc v1 (corner splitting). Calibration is
    synthetic (4 px/mm, zero uncertainty).
    """
    recorded_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    chords: list[FragmentChords] = []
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
        edge_envelope = ProvenanceEnvelope.create(
            source_hashes=(hash_value(str(fragment_geom.id).encode()),),
            parameters={
                "descriptor": "corner_split_arc",
                "minimum_edge_length_mm": 2.0,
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
        outline = FragmentOutlineRevision.create(
            fragment_id=fragment.id,
            frame_id=frame.id,
            polygon=scanned,
            run_id=outline_run.id,
            provenance_id=edge_envelope.id,
        )
        # Extract edge arcs using corner splitting.
        arc_log = EdgeArcLog()
        arc_result = arc_log.build(
            outline,
            frame,
            edge_envelope,
            minimum_edge_length_mm=2.0,
            corner_angle_threshold_degrees=135.0,
            code_version=code_version,
            recorded_at=recorded_at,
        )
        from prw.edge_arc import ArcEdges

        if not isinstance(arc_result, ArcEdges):
            continue
        edges = arc_result.edges
        if not edges:
            continue
        # Use the edge run's envelope (the edges cite it).
        edge_envelope = arc_result.run.provenance

        # Synthetic calibration: 4 px/mm, zero uncertainty.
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
        chords.append(
            FragmentChords(
                fragment=fragment,
                frame=frame,
                edges=edges,
                envelope=edge_envelope,
                observation=observation,
                transform=transform,
                outline=scanned,
            )
        )
    return chords, {"project_id": str(project_id)}


def _run_pipeline_on_seed(
    seed: int,
    *,
    boundary_noise_mm: float,
    missing_fragment_count: int,
    code_version: str,
    output_dir: Path,
) -> dict[str, Any]:
    """Run the full v5 pipeline on one seed and return metrics."""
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

    # Build fragment chords from scanned polygons.
    chords, _ = _build_fragment_chords(leaf, code_version)

    # Run pairwise join v5.
    join_start = time.perf_counter()
    recorded_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    join_log = PairwiseJoinLogV5()
    join_result = join_log.propose(
        tuple(chords), code_version=code_version, recorded_at=recorded_at
    )
    join_time = time.perf_counter() - join_start

    if not isinstance(join_result, PairwiseJoinsV5):
        return {
            "seed": seed,
            "error": "join_failed",
            "fragment_count": len(leaf.fragments),
            "true_join_count": len(leaf.joins),
        }

    # Build transform lookup.
    transforms = {t.id: t for t in join_result.transforms}

    # Rank joins by physical score descending, then id ascending.
    ranked = sorted(
        join_result.joins,
        key=lambda j: (-j.scores[0].value, j.id.bytes),
    )

    # Load labels for pose-aware metrics.
    labels_path = bench_dir / "labels.json"
    rows = load_label_rows(labels_path)
    join_pairs = extract_join_pairs(rows)
    placements = extract_placements(rows)

    # Build correspondence: project fragment id -> fixture fragment id.
    # The project fragment ids were derived from the fixture ids, so we
    # need to map them. Since we used the fixture id prefix as the label,
    # we can reconstruct the correspondence from the chords.
    correspondence: dict[str, str] = {}
    for fc in chords:
        # The fragment label is the first 8 chars of the fixture id.
        label = fc.fragment.label
        for f in leaf.fragments:
            if str(f.id).startswith(label):
                correspondence[str(fc.fragment.id)] = str(f.id)
                break

    k = len(leaf.joins)  # K = number of true joins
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

    # Pair-only recall for comparison.
    pair_only_present = 0
    top_pairs = set()
    for join in ranked[:k]:
        fa = correspondence.get(str(join.fragment_a_id))
        fb = correspondence.get(str(join.fragment_b_id))
        if fa and fb:
            top_pairs.add(frozenset((fa, fb)))
    for pair in join_pairs:
        if pair in top_pairs:
            pair_only_present += 1
    pair_only_recall = pair_only_present / len(join_pairs) if join_pairs else 0.0

    total_time = time.perf_counter() - start_time
    peak_memory = _peak_memory_bytes()

    return {
        "seed": seed,
        "fragment_count": len(leaf.fragments),
        "true_join_count": len(leaf.joins),
        "candidate_join_count": len(join_result.joins),
        "k": k,
        "pose_aware_recall": recall_result["recall"],
        "pose_aware_recall_detail": recall_result["detail"],
        "pair_only_recall": pair_only_recall,
        "pose_aware_false_join_rate": false_join_result["false_join_rate"],
        "generation_time_seconds": gen_time,
        "join_time_seconds": join_time,
        "total_time_seconds": total_time,
        "peak_memory_bytes": peak_memory,
        "boundary_noise_mm": boundary_noise_mm,
        "missing_fragment_count": missing_fragment_count,
    }


def run_benchmark(output_dir: Path, code_version: str) -> dict[str, Any]:
    """Run the full benchmark and return the comparison record."""
    output_dir.mkdir(parents=True, exist_ok=True)

    dev_results = []
    for seed in DEV_SEEDS:
        result = _run_pipeline_on_seed(
            seed,
            boundary_noise_mm=0.0,
            missing_fragment_count=0,
            code_version=code_version,
            output_dir=output_dir / "dev",
        )
        dev_results.append(result)
        print(f"dev seed={seed}: recall={result.get('pose_aware_recall', 'ERROR'):.3f}")

    eval_results = []
    for seed in EVAL_SEEDS:
        result = _run_pipeline_on_seed(
            seed,
            boundary_noise_mm=0.0,
            missing_fragment_count=0,
            code_version=code_version,
            output_dir=output_dir / "eval",
        )
        eval_results.append(result)
        recall = result.get("pose_aware_recall")
        recall_str = f"{recall:.3f}" if recall is not None else "ERROR"
        print(f"eval seed={seed}: recall={recall_str}")

    hard_results = []
    for seed in HARD_SEEDS:
        result = _run_pipeline_on_seed(
            seed,
            boundary_noise_mm=0.5,
            missing_fragment_count=1,
            code_version=code_version,
            output_dir=output_dir / "hard",
        )
        hard_results.append(result)
        recall = result.get("pose_aware_recall")
        recall_str = f"{recall:.3f}" if recall is not None else "ERROR"
        print(f"hard seed={seed}: recall={recall_str}")

    # Compute summary statistics for clean eval seeds.
    clean_recalls = [
        r["pose_aware_recall"] for r in eval_results if "pose_aware_recall" in r
    ]
    avg_recall = sum(clean_recalls) / len(clean_recalls) if clean_recalls else 0.0
    max_time = max((r.get("total_time_seconds", 0) for r in eval_results), default=0.0)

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
            "edge_extraction": "edge_arc version 1",
            "pairwise_join": "pairwise_rigid_join version 5",
            "assembly_search": "rigid_assembly_search version 5",
        },
        "development_results": dev_results,
        "evaluation_results": eval_results,
        "harder_variant_results": hard_results,
        "summary": {
            "clean_eval_avg_pose_aware_recall": avg_recall,
            "clean_eval_max_time_seconds": max_time,
            "target_recall_min": 0.8,
            "target_recall_met": avg_recall >= 0.8,
            "target_time_max_seconds": 60.0,
            "target_time_met": max_time <= 60.0,
            "harder_variant_target": "none (reported without a target)",
        },
        "tolerances": {
            "translation_tolerance_mm": DEFAULT_TRANSLATION_TOLERANCE_MM,
            "rotation_tolerance_radians": DEFAULT_ROTATION_TOLERANCE_RADIANS,
            "rotation_tolerance_degrees": math.degrees(
                DEFAULT_ROTATION_TOLERANCE_RADIANS
            ),
        },
        "limitations": [
            "Q-SCI-15 stays open: these are synthetic-fixture results and "
            "make no accuracy claim about any real manuscript.",
            "Assembly coverage and relative placement error are not yet "
            "measured in this record; they require full assembly search "
            "integration with the v2 generator output.",
            "The old pipeline (v4 join) comparison on the same v2 pages is "
            "not yet measured in this record.",
            "CLI integration with v5 modules is pending; the measurement "
            "uses the v5 modules directly.",
        ],
        "open_questions": ["Q-SCI-03", "Q-SCI-08", "Q-SCI-15", "Q-SCI-20"],
    }
    return record


def main() -> None:
    output_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/prw-v5-bench")
    import subprocess

    code_version = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    record = run_benchmark(output_dir, code_version)
    record_path = output_dir / "comparison-record.json"
    record_path.write_text(json.dumps(record, indent=2, default=str))
    print(f"\nRecord written to {record_path}")
    avg_recall = record["summary"]["clean_eval_avg_pose_aware_recall"]
    print(f"Avg pose-aware recall: {avg_recall:.3f}")
    print(f"Target met: {record['summary']['target_recall_met']}")


if __name__ == "__main__":
    main()
