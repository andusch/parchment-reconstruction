from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import platform
import resource
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

import prw
import prw.cli as cli
from prw.pairwise_join import PairwiseJoinLog
from prw.segment import SegmentationLog


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("full", "stages"), required=True)
    parser.add_argument("--code-version", required=True)
    return parser.parse_args()


def _rank_argv(fixture: Path, code_version: str) -> tuple[list[str], dict[str, str]]:
    manifest_path = fixture / "images" / "image_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pool: list[str] = []
    hashes = {
        "image_manifest.json": "sha256:"
        + hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    }
    for row in manifest["images"]:
        if row["role"] != "fragment":
            continue
        path = fixture / "images" / row["name"]
        payload = path.read_bytes()
        digest = "sha256:" + hashlib.sha256(payload).hexdigest()
        if digest != row["content_hash"]:
            raise ValueError(f"Fixture hash mismatch for {path}")
        hashes[row["name"]] = digest
        pool.extend(["--image", str(row["fragment_id"]), str(path)])
    argv = [
        "rank",
        *pool,
        "--foreground-threshold",
        "1",
        "--code-version",
        code_version,
        "--pixels-per-mm",
        "1",
        "--uncertainty",
        "0.1",
        "--minimum-edge-length-mm",
        "6",
        "--n",
        "12",
    ]
    return argv, hashes


def _environment(
    root: Path, fixture: Path, mode: str, hashes: dict[str, str]
) -> dict[str, Any]:
    prw_path = Path(prw.__file__).resolve()
    source = (root / "src").resolve()
    if source != prw_path.parent.parent:
        raise ValueError(f"Imported {prw_path}, expected code under {source}")
    return {
        "mode": mode,
        "root": str(root),
        "prw_path": str(prw_path),
        "fixture": str(fixture),
        "fixture_hashes": hashes,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
    }


def _full(root: Path, fixture: Path, output: Path, code_version: str) -> None:
    argv, hashes = _rank_argv(fixture, code_version)
    body = _environment(root, fixture, "full", hashes)
    stdout = io.StringIO()
    stderr = io.StringIO()
    tracemalloc.start()
    started = time.perf_counter()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        returncode = cli.main(argv)
    wall = time.perf_counter() - started
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_rss = rss if sys.platform == "darwin" else rss * 1024
    if returncode != 0:
        raise ValueError(f"rank exited {returncode}: {stderr.getvalue()}")
    rank = json.loads(stdout.getvalue())
    envelope = rank["envelope"]
    blob = json.loads(envelope["parameter_blob"])
    body.update(
        {
            "returncode": returncode,
            "wall_seconds": wall,
            "tracemalloc_current_bytes": current,
            "tracemalloc_peak_bytes": peak,
            "peak_rss_bytes": peak_rss,
            "peak_rss_scope": (
                "whole measurement process, including interpreter and imports"
            ),
            "rank_algorithm_name": envelope["algorithm_name"],
            "rank_algorithm_version": envelope["algorithm_version"],
            "rank_parameter_hash": envelope["parameter_hash"],
            "rank_score_name": blob["score"],
            "rank_candidate_count": blob.get("candidate_count", len(rank["joins"])),
            "rank_scores": [row["score"] for row in rank["joins"]],
            "rank_join_ids": [row["id"] for row in rank["joins"]],
        }
    )
    output.write_text(
        json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _stages(root: Path, fixture: Path, output: Path, code_version: str) -> None:
    argv, hashes = _rank_argv(fixture, code_version)
    body = _environment(root, fixture, "stages", hashes)
    segment_calls: list[dict[str, Any]] = []
    join_calls: list[dict[str, Any]] = []
    original_segment = SegmentationLog.segment
    original_join = PairwiseJoinLog.propose

    def measured(
        function: Any, *args: Any, **kwargs: Any
    ) -> tuple[Any, dict[str, Any]]:
        memory_before = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        started = time.perf_counter()
        result = function(*args, **kwargs)
        wall = time.perf_counter() - started
        current, peak = tracemalloc.get_traced_memory()
        return result, {
            "wall_seconds": wall,
            "memory_before_bytes": memory_before,
            "current_memory_bytes": current,
            "peak_memory_bytes": peak,
            "peak_additional_bytes": max(0, peak - memory_before),
            "current_delta_bytes": current - memory_before,
        }

    def segment_wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        result, measurement = measured(original_segment, self, *args, **kwargs)
        run = getattr(result, "run", None)
        envelope = getattr(run, "provenance", None)
        segment_calls.append(
            {
                "label": str(kwargs.get("label", len(segment_calls))),
                "result_type": type(result).__name__,
                "algorithm_version": getattr(envelope, "algorithm_version", None),
                "parameter_hash": getattr(envelope, "parameter_hash", None),
                **measurement,
            }
        )
        return result

    def join_wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        result, measurement = measured(original_join, self, *args, **kwargs)
        run = getattr(result, "run", None)
        envelope = getattr(run, "provenance", None)
        blob = json.loads(envelope.parameter_blob) if envelope is not None else {}
        join_calls.append(
            {
                "result_type": type(result).__name__,
                "algorithm_version": getattr(envelope, "algorithm_version", None),
                "parameter_hash": getattr(envelope, "parameter_hash", None),
                "score_name": blob.get("score"),
                "candidate_count": blob.get("candidate_count"),
                "join_count": len(getattr(result, "joins", ())),
                **measurement,
            }
        )
        return result

    SegmentationLog.segment = segment_wrapper
    PairwiseJoinLog.propose = join_wrapper
    stdout = io.StringIO()
    stderr = io.StringIO()
    tracemalloc.start()
    started = time.perf_counter()
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            returncode = cli.main(argv)
        wall = time.perf_counter() - started
    finally:
        SegmentationLog.segment = original_segment
        PairwiseJoinLog.propose = original_join
        tracemalloc.stop()
    if returncode != 0:
        raise ValueError(f"rank exited {returncode}: {stderr.getvalue()}")
    rank = json.loads(stdout.getvalue())
    body.update(
        {
            "returncode": returncode,
            "wall_seconds_including_instrumentation": wall,
            "segment_calls": segment_calls,
            "join_calls": join_calls,
            "rank_algorithm_version": rank["envelope"]["algorithm_version"],
            "rank_parameter_hash": rank["envelope"]["parameter_hash"],
            "rank_scores": [row["score"] for row in rank["joins"]],
            "rank_join_ids": [row["id"] for row in rank["joins"]],
        }
    )
    output.write_text(
        json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def main() -> None:
    args = _arguments()
    root = args.root.resolve()
    fixture = args.fixture.resolve()
    output = args.output.resolve()
    if args.mode == "full":
        _full(root, fixture, output, args.code_version)
    else:
        _stages(root, fixture, output, args.code_version)


if __name__ == "__main__":
    main()
