from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import subprocess
from pathlib import Path
from typing import Any

BASELINE = Path("/tmp/parchment-reconstruction-mangalia-baseline")
NEW = Path("/tmp/parchment-reconstruction-mangalia")
FIXTURE = Path("/tmp/mangalia-ragged-final-default")
OUTPUT = Path("/tmp/mangalia-perf")
SCRIPT = Path("/tmp/mangalia_measure_rank.py")
CODE = "5b668f1ffdb78d4fbe5781c09a006038db29ecae"
VERSIONS = (("previous", BASELINE), ("new", NEW))
MEASURED_RUNS = 5


def _source_tree(root: Path, label: str) -> dict[str, str]:
    index = OUTPUT / f"index-{label}"
    env = dict(os.environ, GIT_INDEX_FILE=str(index))

    def git(*args: str) -> str:
        completed = subprocess.run(
            ["git", "-C", str(root), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise ValueError(completed.stderr)
        return completed.stdout.strip()

    git("read-tree", "HEAD")
    git("add", "--", "src/prw")
    tree = git("write-tree", "--prefix=src/prw")
    head = git("rev-parse", "HEAD")
    return {"head_commit": head, "source_tree": tree}


def _run(mode: str, label: str, root: Path, repetition: int) -> dict[str, Any]:
    suffix = "warmup" if repetition == 0 else f"run-{repetition}"
    output = OUTPUT / f"{mode}-{label}-{suffix}.json"
    completed = subprocess.run(
        [
            "uv",
            "run",
            "--project",
            str(root),
            "python",
            str(SCRIPT),
            "--root",
            str(root),
            "--fixture",
            str(FIXTURE),
            "--output",
            str(output),
            "--mode",
            mode,
            "--code-version",
            CODE,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise ValueError(
            f"{mode} {label} repetition {repetition} failed\n"
            f"{completed.stdout}\n{completed.stderr}"
        )
    body = json.loads(output.read_text(encoding="utf-8"))
    print(mode, label, suffix, "ok", flush=True)
    return body


def _distribution(values: list[float]) -> dict[str, float | int]:
    return {
        "run_count": len(values),
        "mean": statistics.fmean(values),
        "median": statistics.median(values),
        "stdev": statistics.stdev(values) if len(values) > 1 else 0.0,
        "min": min(values),
        "max": max(values),
    }


def _aggregate_full(runs: list[dict[str, Any]]) -> dict[str, Any]:
    first = runs[0]
    for run in runs[1:]:
        for key in (
            "rank_parameter_hash",
            "rank_scores",
            "rank_join_ids",
            "fixture_hashes",
        ):
            if run[key] != first[key]:
                raise ValueError(f"Full-rank output changed across runs: {key}")
    return {
        "wall_seconds": _distribution([run["wall_seconds"] for run in runs]),
        "tracemalloc_peak_bytes": _distribution(
            [float(run["tracemalloc_peak_bytes"]) for run in runs]
        ),
        "peak_rss_bytes": _distribution([float(run["peak_rss_bytes"]) for run in runs]),
        "rank_algorithm_name": first["rank_algorithm_name"],
        "rank_algorithm_version": first["rank_algorithm_version"],
        "rank_parameter_hash": first["rank_parameter_hash"],
        "rank_score_name": first["rank_score_name"],
        "rank_candidate_count": first["rank_candidate_count"],
        "rank_scores": first["rank_scores"],
        "rank_join_ids": first["rank_join_ids"],
        "platform": first["platform"],
        "machine": first["machine"],
        "python_version": first["python_version"],
        "fixture_hashes": first["fixture_hashes"],
    }


def _aggregate_stages(runs: list[dict[str, Any]]) -> dict[str, Any]:
    first = runs[0]
    for run in runs[1:]:
        for key in (
            "rank_parameter_hash",
            "rank_scores",
            "rank_join_ids",
            "fixture_hashes",
        ):
            if run[key] != first[key]:
                raise ValueError(f"Staged-rank output changed across runs: {key}")
    labels = [row["label"] for row in first["segment_calls"]]
    segments: dict[str, Any] = {}
    for index, label in enumerate(labels):
        calls = [run["segment_calls"][index] for run in runs]
        if any(call["label"] != label for call in calls):
            raise ValueError("Segment call order changed across runs")
        segments[label] = {
            "algorithm_version": calls[0]["algorithm_version"],
            "result_type": calls[0]["result_type"],
            "wall_seconds": _distribution([call["wall_seconds"] for call in calls]),
            "peak_additional_bytes": _distribution(
                [float(call["peak_additional_bytes"]) for call in calls]
            ),
            "current_delta_bytes": _distribution(
                [float(call["current_delta_bytes"]) for call in calls]
            ),
        }
    total_segment_wall = [
        sum(call["wall_seconds"] for call in run["segment_calls"]) for run in runs
    ]
    join_calls = [run["join_calls"][0] for run in runs]
    if any(len(run["join_calls"]) != 1 for run in runs):
        raise ValueError("Expected one join call per rank")
    return {
        "segment_labels": labels,
        "segments": segments,
        "segment_total_wall_seconds": _distribution(total_segment_wall),
        "segment_max_peak_additional_bytes": _distribution(
            [
                float(
                    max(call["peak_additional_bytes"] for call in run["segment_calls"])
                )
                for run in runs
            ]
        ),
        "join": {
            "algorithm_version": join_calls[0]["algorithm_version"],
            "parameter_hash": join_calls[0]["parameter_hash"],
            "score_name": join_calls[0]["score_name"],
            "candidate_count": join_calls[0]["candidate_count"],
            "join_count": join_calls[0]["join_count"],
            "wall_seconds": _distribution(
                [call["wall_seconds"] for call in join_calls]
            ),
            "peak_additional_bytes": _distribution(
                [float(call["peak_additional_bytes"]) for call in join_calls]
            ),
            "current_delta_bytes": _distribution(
                [float(call["current_delta_bytes"]) for call in join_calls]
            ),
        },
        "rank_algorithm_version": first["rank_algorithm_version"],
        "rank_parameter_hash": first["rank_parameter_hash"],
        "rank_scores": first["rank_scores"],
        "rank_join_ids": first["rank_join_ids"],
        "platform": first["platform"],
        "machine": first["machine"],
        "python_version": first["python_version"],
        "fixture_hashes": first["fixture_hashes"],
    }


def main() -> None:
    global BASELINE, NEW, FIXTURE, OUTPUT, SCRIPT, CODE, VERSIONS, MEASURED_RUNS
    parser = argparse.ArgumentParser()
    parser.add_argument("--previous-root", type=Path, required=True)
    parser.add_argument("--new-root", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--rank-script",
        type=Path,
        default=Path(__file__).with_name("measure_rank.py"),
    )
    parser.add_argument("--code-version", default=CODE)
    parser.add_argument("--runs", type=int, default=MEASURED_RUNS)
    args = parser.parse_args()
    if args.runs < 2:
        raise ValueError("At least two measured runs are required")
    BASELINE = args.previous_root.resolve()
    NEW = args.new_root.resolve()
    FIXTURE = args.fixture.resolve()
    OUTPUT = args.output.resolve()
    SCRIPT = args.rank_script.resolve()
    CODE = args.code_version
    MEASURED_RUNS = args.runs
    VERSIONS = (("previous", BASELINE), ("new", NEW))
    OUTPUT.mkdir(parents=True, exist_ok=True)
    raw: dict[str, Any] = {"measured_runs": MEASURED_RUNS, "warmup_runs": 1}
    for mode in ("full", "stages"):
        for repetition in range(MEASURED_RUNS + 1):
            order = VERSIONS if repetition % 2 == 0 else tuple(reversed(VERSIONS))
            for label, root in order:
                body = _run(mode, label, root, repetition)
                key = f"{mode}_{label}"
                raw.setdefault(key, []).append(body)
    summary: dict[str, Any] = {
        "record": "MangaliaPerformanceMeasurement",
        "code_version": CODE,
        "fixture": str(FIXTURE),
        "measurement_script": str(SCRIPT),
        "measurement_script_sha256": "sha256:"
        + hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
        "measured_runs_per_version_and_mode": MEASURED_RUNS,
        "warmup_runs_per_version_and_mode": 1,
        "run_order": "alternating previous/new to reduce drift",
        "versions": {label: _source_tree(root, label) for label, root in VERSIONS},
        "limitations": [
            "One small four-fragment synthetic fixture; no real-manuscript claim.",
            (
                "Wall time covers cli.main and excludes process startup "
                "and module imports."
            ),
            (
                "Stage wall time includes instrumentation and is reported "
                "separately from full-rank wall time."
            ),
            "tracemalloc measures Python allocations, not native allocations or RSS.",
            (
                "Full-command tracemalloc peak is dominated by the existing "
                "read(MAX_INPUT_BYTES + 1) input-cap request, about 2 GB "
                "on both versions."
            ),
            (
                "Stage peak_additional_bytes is the high-water increase "
                "above traced memory at stage entry, not total process RSS."
            ),
            (
                "peak_rss_bytes covers the whole measurement process, "
                "including interpreter and imports; macOS reports bytes "
                "and Linux reports KiB, normalized here."
            ),
            (
                f"{MEASURED_RUNS} measured runs describe spread on this host; "
                "they do not establish a general performance ratio."
            ),
        ],
    }
    for label, _root in VERSIONS:
        full_runs = raw[f"full_{label}"][1:]
        stage_runs = raw[f"stages_{label}"][1:]
        full = _aggregate_full(full_runs)
        stages = _aggregate_stages(stage_runs)
        if (
            full["rank_scores"] != stages["rank_scores"]
            or full["rank_join_ids"] != stages["rank_join_ids"]
        ):
            raise ValueError(f"Full and staged rank outputs differ for {label}")
        if full["fixture_hashes"] != stages["fixture_hashes"]:
            raise ValueError(f"Fixture changed during measurement for {label}")
        summary[label] = {
            "full_rank": full,
            "stages": stages,
            "raw_runs": {
                "full": [
                    f"full-{label}-run-{index}.json"
                    for index in range(1, MEASURED_RUNS + 1)
                ],
                "stages": [
                    f"stages-{label}-run-{index}.json"
                    for index in range(1, MEASURED_RUNS + 1)
                ],
            },
        }
    if (
        summary["previous"]["full_rank"]["fixture_hashes"]
        != summary["new"]["full_rank"]["fixture_hashes"]
    ):
        raise ValueError("Previous and new fixture hashes differ")
    destination = OUTPUT / "summary.json"
    destination.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(destination)
    for label, _root in VERSIONS:
        full = summary[label]["full_rank"]
        stages = summary[label]["stages"]
        print(
            label,
            "full wall mean",
            full["wall_seconds"]["mean"],
            "peak RSS mean",
            full["peak_rss_bytes"]["mean"],
            "segment wall mean",
            stages["segment_total_wall_seconds"]["mean"],
            "join wall mean",
            stages["join"]["wall_seconds"]["mean"],
            "join peak additional mean",
            stages["join"]["peak_additional_bytes"]["mean"],
        )


if __name__ == "__main__":
    main()
