"""Region intersection-over-union for machine line detection.

The unit is the outline-agreement unit in ``docs/EVALUATION.md``:
intersection-over-union of two polygons in one named frame. This report
uses ``fragment_local_mm`` only. Mixed frames are refused. The reference
is a frozen ``kind: line_geometry`` row. The writer reads ``labels.json``.
The detector does not.

Every reference region is listed. An unmatched reference is included at
intersection-over-union 0. A predicted region with no reference is listed
and kept. Pairs are greedy, one to one, by intersection-over-union, with
ties broken by reference index then predicted index. There is no pass
threshold and no single best score. Baseline distance and reading order
are not scored.

The claim is ``synthetic-fixture result``. The limiting question is
``Q-SCI-15``. The first report sets ``previous_report`` to ``absent`` and
states that no previous line-detection report exists. A later report names
the previous file and leaves that file unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from prw.identity import (
    ABSENT,
    canonical_json_bytes,
    hash_value,
    require_hash,
    write_new_file,
)
from prw.line_detect import ALGORITHM_NAME, ALGORITHM_VERSION
from prw.outline_agreement import polygon_iou
from prw.provenance import ProvenanceEnvelope
from prw.synthetic_tear import require_fixture_destination

_FRAME = "fragment_local_mm"
_KIND = "line_geometry"
_NO_PREVIOUS = "No previous line-detection report exists."
_REPORT_DIRECTORY = "line_detection"
_REPORT_PREFIX = "line-detection-"
_CLAIM = "synthetic-fixture result"
_METRIC = "region_intersection_over_union"
_UNIT = "intersection_over_union"
_REFERENCE = "frozen kind: line_geometry region"
_DOES_NOT_MEASURE = "accuracy on a real manuscript"
_LIMITS = ("Q-SCI-15",)


def write_line_detection(
    benchmarks_dir: Path,
    *,
    images_dir: Path,
    envelope: ProvenanceEnvelope,
    predicted_regions: Sequence[Sequence[object]],
    frame: str,
) -> Path:
    """Write one line-detection report under ``benchmarks_dir``.

    ``predicted_regions`` are polygons in ``frame``. ``frame`` must be
    ``fragment_local_mm``. The function reads ``labels.json`` and does not
    modify it.
    """
    if frame != _FRAME:
        raise ValueError("Line detection scores fragment_local_mm.")
    _require_envelope(envelope)
    if isinstance(predicted_regions, str | bytes) or not isinstance(
        predicted_regions, Sequence
    ):
        raise TypeError("Predicted regions are polygons.")
    benchmarks = require_fixture_destination(benchmarks_dir)
    images = require_fixture_destination(images_dir)
    if benchmarks.resolve() == images.resolve():
        raise ValueError(
            "Line images and the BenchmarkLabel store are different directories."
        )
    label_path = benchmarks / "labels.json"
    label_bytes = _read(
        label_path, "A label file with no line_geometry row is refused."
    )
    manifest_path = images / "image_manifest.json"
    manifest_bytes = _read(manifest_path, "An image manifest lists the fixture images.")
    rows = _label_rows(label_bytes)
    manifest = _manifest(manifest_bytes)
    fragment_hash = _fragment_hash(manifest, images)
    if envelope.source_hashes != (fragment_hash,):
        raise ValueError("The report cites the fragment image hash.")
    predictions = tuple(_polygon(item) for item in predicted_regions)
    paired_references, paired_predictions = _pair(rows, predictions)
    report_dir = benchmarks / _REPORT_DIRECTORY
    previous = _previous_report(report_dir)
    body: dict[str, Any] = {
        "algorithm_name": envelope.algorithm_name,
        "algorithm_version": envelope.algorithm_version,
        "parameter_blob": envelope.parameter_blob,
        "parameter_hash": envelope.parameter_hash,
        "code_version": envelope.code_version,
        "model_hash": envelope.model_hash,
        "random_seed": ABSENT,
        "decoder_name": envelope.decoder_name,
        "decoder_version": envelope.decoder_version,
        "source_hashes": envelope.source_hashes,
        "fixture_manifest_hash": hash_value(manifest_bytes),
        "fixture_manifest_hashes": manifest,
        "freeze_identifier": hash_value(label_bytes),
        "reference": _REFERENCE,
        "metric": _METRIC,
        "unit": _UNIT,
        "frame": _FRAME,
        "claim": _CLAIM,
        "pass_threshold": ABSENT,
        "htr_called": False,
        "recognition": (
            "No line yields no HTR call."
            if not predictions
            else "Line detection does not call HTR."
        ),
        "reference_regions": paired_references,
        "predicted_regions": paired_predictions,
        "does_not_measure": _DOES_NOT_MEASURE,
        "limiting_questions": list(_LIMITS),
        "previous_report": ABSENT if previous is None else previous.name,
        "previous_report_statement": (
            _NO_PREVIOUS
            if previous is None
            else f"The previous line-detection report is {previous.name}."
        ),
    }
    if previous is not None:
        body["previous_reference_regions"] = _previous_references(previous)
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / _report_name(_next_index(report_dir))
    if path.name == "labels.json":
        raise ValueError("Overwriting labels.json is refused.")
    try:
        write_new_file(path, canonical_json_bytes(body))
    except ValueError as exc:
        raise ValueError("A line-detection report is a new file.") from exc
    if label_path.read_bytes() != label_bytes:
        raise ValueError("Overwriting labels.json is refused.")
    if manifest_path.read_bytes() != manifest_bytes:
        raise ValueError("Overwriting the image manifest is refused.")
    return path


def _require_envelope(envelope: ProvenanceEnvelope) -> None:
    if not isinstance(envelope, ProvenanceEnvelope):
        raise TypeError("The report copies the line-detection envelope.")
    if envelope.random_seed is not None:
        raise ValueError("Line detection is deterministic.")
    copied = (
        envelope.algorithm_name == ALGORITHM_NAME
        and envelope.algorithm_version == ALGORITHM_VERSION
        and envelope.model_hash.startswith("sha256:")
    )
    if not copied:
        raise ValueError("The report copies the bundled_kraken_segmenter envelope.")
    require_hash(envelope.model_hash)


def _pair(
    rows: tuple[dict[str, Any], ...],
    predictions: tuple[tuple[tuple[float, float], ...], ...],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    references = tuple(_polygon(row["region"]) for row in rows)
    scores: dict[tuple[int, int], float] = {}
    for ref_index, reference in enumerate(references):
        for pred_index, predicted in enumerate(predictions):
            scores[(ref_index, pred_index)] = polygon_iou(
                predicted,
                reference,
                predicted_frame=_FRAME,
                reference_frame=_FRAME,
            )
    unused_references = set(range(len(references)))
    unused_predictions = set(range(len(predictions)))
    chosen: dict[int, tuple[int, float]] = {}
    chosen_prediction: dict[int, tuple[int, float]] = {}
    while unused_references and unused_predictions:
        candidates = [
            (scores[(ref_index, pred_index)], ref_index, pred_index)
            for ref_index in unused_references
            for pred_index in unused_predictions
            if scores[(ref_index, pred_index)] > 0
        ]
        if not candidates:
            break
        candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
        value, ref_index, pred_index = candidates[0]
        unused_references.remove(ref_index)
        unused_predictions.remove(pred_index)
        chosen[ref_index] = (pred_index, value)
        chosen_prediction[pred_index] = (ref_index, value)
    reference_rows: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        pair = chosen.get(index)
        reference_rows.append(
            {
                "id": row["id"],
                "region": _json_polygon(references[index]),
                "intersection_over_union": 0.0 if pair is None else pair[1],
                "predicted_index": ABSENT if pair is None else pair[0],
            }
        )
    predicted_rows: list[dict[str, Any]] = []
    for index, polygon in enumerate(predictions):
        pair = chosen_prediction.get(index)
        predicted_rows.append(
            {
                "region": _json_polygon(polygon),
                "intersection_over_union": 0.0 if pair is None else pair[1],
                "reference_id": ABSENT if pair is None else rows[pair[0]]["id"],
            }
        )
    return reference_rows, predicted_rows


def _label_rows(payload: bytes) -> tuple[dict[str, Any], ...]:
    try:
        loaded = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ValueError("A label file with no line_geometry row is refused.") from exc
    if not isinstance(loaded, list) or not loaded:
        raise ValueError("A label file with no line_geometry row is refused.")
    rows: list[dict[str, Any]] = []
    fragment_ids: set[str] = set()
    outline_ids: set[str] = set()
    for item in loaded:
        if not isinstance(item, dict):
            raise ValueError("A line_geometry row is a JSON object.")
        if item.get("kind") != _KIND:
            raise ValueError("This comparison scores kind line_geometry.")
        if item.get("frame") != _FRAME:
            raise ValueError("Line detection scores fragment_local_mm.")
        if "text" in item or "order" in item or "order_index" in item:
            raise ValueError("A line_geometry row has no transcription and no order.")
        fragment_id = item.get("fragment_id")
        outline_id = item.get("outline_revision_id")
        label_id = item.get("id")
        if not isinstance(fragment_id, str) or not isinstance(outline_id, str):
            raise ValueError("A line_geometry row cites its fragment and outline.")
        if not isinstance(label_id, str) or label_id == "":
            raise ValueError("A line_geometry row has an id.")
        fragment_ids.add(fragment_id)
        outline_ids.add(outline_id)
        rows.append(item)
    if len(fragment_ids) != 1 or len(outline_ids) != 1:
        raise ValueError("The fixture scores one fragment outline.")
    return tuple(rows)


def _manifest(payload: bytes) -> list[dict[str, Any]]:
    try:
        loaded = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ValueError("An image manifest lists the fixture images.") from exc
    images = loaded.get("images") if isinstance(loaded, dict) else None
    if not isinstance(images, list) or not images:
        raise ValueError("An image manifest lists the fixture images.")
    entries: list[dict[str, Any]] = []
    for item in images:
        if not isinstance(item, dict):
            raise ValueError("An image manifest lists the fixture images.")
        role = item.get("role")
        name = item.get("name")
        digest = item.get("content_hash")
        length = item.get("byte_length")
        width = item.get("width")
        height = item.get("height")
        if role not in {"page", "fragment"} or not isinstance(name, str):
            raise ValueError("An image manifest lists the page and the fragment.")
        if not isinstance(digest, str) or require_hash(digest) == ABSENT:
            raise ValueError("An image manifest hash is a sha256 digest.")
        if isinstance(length, bool) or not isinstance(length, int) or length < 1:
            raise ValueError("An image manifest records a byte length.")
        if isinstance(width, bool) or not isinstance(width, int) or width < 1:
            raise ValueError("An image manifest records width and height.")
        if isinstance(height, bool) or not isinstance(height, int) or height < 1:
            raise ValueError("An image manifest records width and height.")
        entries.append(
            {
                "role": role,
                "name": name,
                "content_hash": digest,
                "byte_length": length,
                "width": width,
                "height": height,
            }
        )
    roles = {entry["role"] for entry in entries}
    if roles != {"page", "fragment"}:
        raise ValueError("An image manifest lists the page and the fragment.")
    return entries


def _fragment_hash(manifest: Sequence[dict[str, Any]], images: Path) -> str:
    fragments = [entry for entry in manifest if entry["role"] == "fragment"]
    if len(fragments) != 1:
        raise ValueError("The fixture has one fragment image.")
    entry = fragments[0]
    path = images / str(entry["name"])
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise ValueError("The fragment image is missing.") from exc
    digest = hash_value(payload)
    if digest != entry["content_hash"] or len(payload) != entry["byte_length"]:
        raise ValueError("The fragment image does not match the manifest.")
    return digest


def _polygon(value: object) -> tuple[tuple[float, float], ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise ValueError("A region is a polygon.")
    points: list[tuple[float, float]] = []
    for item in value:
        if (
            isinstance(item, str | bytes)
            or not isinstance(item, Sequence)
            or len(item) != 2
        ):
            raise ValueError("A region vertex is an x and a y.")
        x_coord, y_coord = item
        if isinstance(x_coord, bool) or not isinstance(x_coord, int | float):
            raise ValueError("A region vertex is an x and a y.")
        if isinstance(y_coord, bool) or not isinstance(y_coord, int | float):
            raise ValueError("A region vertex is an x and a y.")
        points.append((float(x_coord), float(y_coord)))
    if len(points) < 3:
        raise ValueError("A region has at least 3 vertices.")
    return tuple(points)


def _json_polygon(
    polygon: tuple[tuple[float, float], ...],
) -> list[list[float]]:
    return [[x_coord, y_coord] for x_coord, y_coord in polygon]


def _read(path: Path, message: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ValueError(message) from exc


def _previous_report(report_dir: Path) -> Path | None:
    if not report_dir.is_dir():
        return None
    reports = sorted(
        path
        for path in report_dir.iterdir()
        if path.is_file() and _report_index(path.name) is not None
    )
    if not reports:
        return None
    return reports[-1]


def _previous_references(path: Path) -> list[dict[str, Any]]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("A line-detection report lists every reference region.")
    rows = loaded.get("reference_regions")
    if not isinstance(rows, list):
        raise ValueError("A line-detection report lists every reference region.")
    copied: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError("A line-detection report lists every reference region.")
        copied.append(dict(item))
    return copied


def _report_index(name: str) -> int | None:
    if not name.startswith(_REPORT_PREFIX) or not name.endswith(".json"):
        return None
    suffix = name[len(_REPORT_PREFIX) : -len(".json")]
    if len(suffix) != 4 or not suffix.isdecimal():
        return None
    return int(suffix)


def _next_index(report_dir: Path) -> int:
    if not report_dir.is_dir():
        return 1
    indexes = [
        index
        for path in report_dir.iterdir()
        if (index := _report_index(path.name)) is not None
    ]
    if not indexes:
        return 1
    return max(indexes) + 1


def _report_name(index: int) -> str:
    return f"{_REPORT_PREFIX}{index:04d}.json"
