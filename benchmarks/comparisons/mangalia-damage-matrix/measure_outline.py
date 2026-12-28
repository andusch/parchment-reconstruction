from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path
from typing import Any

import prw
from prw.identity import hash_value
from prw.outline_agreement import write_outline_agreement
from prw.segment import SegmentationLog, SegmentedOutline, pool_project_id
from prw.synthetic_tear import (
    fragment_polygon_in_source_pixels,
    generate_synthetic_leaf,
)

CODE = "5b668f1ffdb78d4fbe5781c09a006038db29ecae"
RECORDED = "2020-01-01T00:00:00Z"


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
    prw_path = Path(prw.__file__).resolve()
    if (root / "src").resolve() != prw_path.parent.parent:
        raise ValueError(f"Imported {prw_path}, expected code under {root / 'src'}")
    benchmarks = work / "benchmarks"
    images = work / "images"
    leaf = generate_synthetic_leaf(
        benchmarks,
        images_dir=images,
        missing_fragment_percentage=0.0,
        edge_erosion=0.15,
        rotation=0.3,
        lighting_variation=0.25,
        random_seed=3,
        code_version=CODE,
    )
    frozen_labels = (fixture / "benchmarks" / "labels.json").read_bytes()
    if (benchmarks / "labels.json").read_bytes() != frozen_labels:
        raise ValueError("Regenerated labels differ from the frozen fixture")
    frozen_manifest = json.loads(
        (fixture / "images" / "image_manifest.json").read_text(encoding="utf-8")
    )
    frozen_hashes = {
        row["name"]: row["content_hash"] for row in frozen_manifest["images"]
    }
    for row in leaf.images:
        payload = (images / row.name).read_bytes()
        if hash_value(payload) != frozen_hashes[row.name]:
            raise ValueError(f"Regenerated image differs: {row.name}")
    rows: list[dict[str, Any]] = []
    for geometry in leaf.fragments:
        name = f"fragment-{geometry.id}.tif"
        path = fixture / "images" / name
        payload = path.read_bytes()
        result = SegmentationLog().segment(
            payload,
            project_id=pool_project_id(str(geometry.id)),
            label=str(geometry.id),
            foreground_threshold=1,
            code_version=CODE,
            recorded_at=RECORDED,
            expected_hash=frozen_hashes[name],
        )
        if not isinstance(result, SegmentedOutline):
            raise ValueError(f"Segmentation did not complete for {name}: {result}")
        reference = fragment_polygon_in_source_pixels(geometry.page_polygon)
        report_dir = benchmarks / "outline" / str(geometry.id)
        report = write_outline_agreement(
            report_dir,
            envelope=result.run.provenance,
            frame="source_pixels",
            pairs=((result.outline.polygon, reference),),
            fixture_image_hashes=(frozen_hashes[name],),
        )
        body = json.loads(report.read_text(encoding="utf-8"))
        rows.append(
            {
                "fragment_id": str(geometry.id),
                "image": name,
                "image_hash": frozen_hashes[name],
                "iou": body["ious"][0],
                "ground_truth_freeze": body["ground_truth_freeze"],
                "algorithm_name": body["algorithm_name"],
                "algorithm_version": body["algorithm_version"],
                "parameter_hash": body["parameter_hash"],
                "parameter_blob": json.loads(result.run.provenance.parameter_blob),
                "provenance": result.run.provenance.content_mapping(),
                "code_version": body["code_version"],
                "model_hash": body["model_hash"],
                "random_seed": body["random_seed"],
                "limiting_questions": body["limiting_questions"],
                "report_sha256": "sha256:"
                + hashlib.sha256(report.read_bytes()).hexdigest(),
                "report_path": str(report),
                "outline_sha256": hash_value(
                    json.dumps(result.outline.polygon, separators=(",", ":")).encode()
                ),
            }
        )
    rows.sort(key=lambda row: row["fragment_id"])
    output = args.output.resolve()
    output.write_text(
        json.dumps(
            {
                "record": "MangaliaOutlineAgreement",
                "label": "synthetic",
                "root": str(root),
                "prw_path": str(prw_path),
                "fixture": str(fixture),
                "label_file_hash": hash_value(frozen_labels),
                "generator_parameter_hash": leaf.envelope.parameter_hash,
                "generator_random_seed": leaf.envelope.random_seed,
                "platform": platform.platform(),
                "python_version": platform.python_version(),
                "mean_iou": sum(row["iou"] for row in rows) / len(rows),
                "rows": rows,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    print(output)


if __name__ == "__main__":
    main()
