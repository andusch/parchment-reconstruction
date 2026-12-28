"""Measure all Stage C metrics on the frozen ragged synthetic leaf.

Runs the existing metrics (join recall at K=1,3; placement error at N=2;
assembly join presence at N=2) and the new metrics (false-join rate at
K=1,3; assembly coverage at N=2) on the same frozen fixture. Captures
runtime and peak memory for each command. Verifies the frozen labels are
unchanged after scoring.

All results are synthetic-fixture results. Q-SCI-15 blocks any accuracy
claim on a real manuscript.
"""

from __future__ import annotations

import hashlib
import json
import platform
import resource
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

CODE = "5b668f1ffdb78d4fbe5781c09a006038db29ecae"


def _digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _run_timed(argv: list[str], cwd: Path) -> dict[str, Any]:
    started = time.perf_counter()
    completed = subprocess.run(
        argv, capture_output=True, text=True, check=False, cwd=cwd
    )
    wall = time.perf_counter() - started
    rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    peak_rss = rss if sys.platform == "darwin" else rss * 1024
    if completed.returncode != 0:
        raise ValueError(
            f"Command failed: {argv[0:3]}\n"
            f"stdout: {completed.stdout[:500]}\n"
            f"stderr: {completed.stderr[:500]}"
        )
    return {
        "argv": argv,
        "returncode": completed.returncode,
        "wall_seconds": wall,
        "peak_rss_bytes": peak_rss,
        "stdout": completed.stdout,
    }


def main() -> None:
    root = Path(__file__).resolve().parent.parent.parent.parent
    fixture = Path("/tmp/stage-c-fixture")
    output = Path("/tmp/stage-c-results")
    output.mkdir(parents=True, exist_ok=True)

    manifest = json.loads(
        (fixture / "images" / "image_manifest.json").read_text(encoding="utf-8")
    )
    fragments = [row for row in manifest["images"] if row["role"] == "fragment"]

    pool: list[str] = []
    correspondence: list[str] = []
    for row in fragments:
        fid = str(row["fragment_id"])
        path = fixture / "images" / row["name"]
        pool.extend(["--image", fid, str(path)])
        correspondence.extend(["--correspondence", f"{fid}={fid}"])

    scale = [
        "--foreground-threshold",
        "1",
        "--code-version",
        CODE,
        "--pixels-per-mm",
        "1",
        "--uncertainty",
        "0.1",
        "--minimum-edge-length-mm",
        "6",
    ]
    assembly = [
        "--n",
        "2",
        "--translation-tolerance-mm",
        "1",
        "--rotation-tolerance-radians",
        "1",
        "--min-width-mm",
        "0",
        "--max-width-mm",
        "1000",
        "--min-height-mm",
        "0",
        "--max-height-mm",
        "1000",
        "--benchmarks",
        str(fixture / "benchmarks"),
    ]
    benchmarks = ["--benchmarks", str(fixture / "benchmarks")]

    labels_before = (fixture / "benchmarks" / "labels.json").read_bytes()
    provenance_before = (fixture / "benchmarks" / "provenance.json").read_bytes()

    results: dict[str, Any] = {
        "record": "StageCMetricsMeasurement",
        "label": "synthetic",
        "fixture": str(fixture),
        "label_file_hash": _digest(fixture / "benchmarks" / "labels.json"),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "code_version": CODE,
        "commands": {},
    }

    commands: list[tuple[str, list[str]]] = [
        (
            "recall_k1",
            ["recall", *pool, *scale, *benchmarks, "--k", "1", *correspondence],
        ),
        (
            "recall_k3",
            ["recall", *pool, *scale, *benchmarks, "--k", "3", *correspondence],
        ),
        (
            "false_join_rate_k1",
            [
                "false-join-rate",
                *pool,
                *scale,
                *benchmarks,
                "--k",
                "1",
                *correspondence,
            ],
        ),
        (
            "false_join_rate_k3",
            [
                "false-join-rate",
                *pool,
                *scale,
                *benchmarks,
                "--k",
                "3",
                *correspondence,
            ],
        ),
        (
            "placement_error_n2",
            ["placement-error", *pool, *scale, *assembly, *correspondence],
        ),
        (
            "join_presence_n2",
            ["join-presence", *pool, *scale, *assembly, *correspondence],
        ),
        (
            "assembly_coverage_n2",
            ["assembly-coverage", *pool, *scale, *assembly, *correspondence],
        ),
    ]

    for name, cmd_args in commands:
        argv = ["uv", "run", "prw", *cmd_args]
        measured = _run_timed(argv, root)
        body = json.loads(measured["stdout"])
        results["commands"][name] = {
            "wall_seconds": measured["wall_seconds"],
            "peak_rss_bytes": measured["peak_rss_bytes"],
            "report": body,
        }
        (output / f"{name}.json").write_text(
            json.dumps(results["commands"][name], indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(
            f"{name}: wall={measured['wall_seconds']:.4f}s "
            f"rss={measured['peak_rss_bytes']}"
        )

    labels_after = (fixture / "benchmarks" / "labels.json").read_bytes()
    provenance_after = (fixture / "benchmarks" / "provenance.json").read_bytes()
    results["labels_unchanged"] = labels_before == labels_after
    results["provenance_unchanged"] = provenance_before == provenance_after
    if not results["labels_unchanged"]:
        raise ValueError("labels.json changed after scoring")
    if not results["provenance_unchanged"]:
        raise ValueError("provenance.json changed after scoring")

    (output / "summary.json").write_text(
        json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"\nSummary written to {output / 'summary.json'}")
    print(f"labels_unchanged: {results['labels_unchanged']}")


if __name__ == "__main__":
    main()
