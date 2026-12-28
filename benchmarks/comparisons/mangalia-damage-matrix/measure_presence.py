from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any

CODE = "5b668f1ffdb78d4fbe5781c09a006038db29ecae"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    fixture = args.fixture.resolve()
    work = args.work.resolve()
    benchmarks = work / "benchmarks"
    benchmarks.mkdir(parents=True)
    for name in ("labels.json", "provenance.json"):
        shutil.copyfile(fixture / "benchmarks" / name, benchmarks / name)
    labels_before = (benchmarks / "labels.json").read_bytes()
    manifest = json.loads(
        (fixture / "images" / "image_manifest.json").read_text(encoding="utf-8")
    )
    argv = [
        "uv",
        "run",
        "--project",
        str(root),
        "python",
        "-m",
        "prw.cli",
        "join-presence",
    ]
    for row in manifest["images"]:
        if row["role"] != "fragment":
            continue
        fixture_id = str(row["fragment_id"])
        path = fixture / "images" / row["name"]
        argv.extend(["--image", fixture_id, str(path)])
        argv.extend(["--correspondence", f"{fixture_id}={fixture_id}"])
    argv.extend(
        [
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
            str(benchmarks),
        ]
    )
    completed = subprocess.run(argv, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise ValueError(
            f"join-presence failed: {completed.stdout}\n{completed.stderr}"
        )
    if (benchmarks / "labels.json").read_bytes() != labels_before:
        raise ValueError("join-presence changed the frozen labels")
    body = json.loads(completed.stdout)
    reports = sorted((benchmarks / "assembly_join_presence").glob("*.json"))
    if len(reports) != 1:
        raise ValueError(f"Expected one report, found {reports}")
    report = reports[0]
    result: dict[str, Any] = {
        "record": "MangaliaAssemblyJoinPresence",
        "label": "synthetic",
        "root": str(root),
        "fixture": str(fixture),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "command": argv,
        "label_file_hash": "sha256:" + hashlib.sha256(labels_before).hexdigest(),
        "labels_unchanged": True,
        "presence": body["presence"],
        "n": body["n"],
        "metric": body["metric"],
        "unit": body["unit"],
        "algorithm_name": body["algorithm_name"],
        "algorithm_version": body["algorithm_version"],
        "parameter_hash": body["parameter_hash"],
        "code_version": body["code_version"],
        "model_hash": body["model_hash"],
        "random_seed": body["random_seed"],
        "limiting_questions": body["limiting_questions"],
        "fixture_list": body["fixture_list"],
        "report_path": str(report),
        "report_sha256": "sha256:" + hashlib.sha256(report.read_bytes()).hexdigest(),
    }
    output = args.output.resolve()
    output.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(output)


if __name__ == "__main__":
    main()
