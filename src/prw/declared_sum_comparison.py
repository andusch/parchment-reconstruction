"""Benchmark comparison for ``declared_weighted_sum`` version ``1``.

Weights stay fixed before scoring. The language inputs are fixture
``synthetic_language_quality`` version ``1``. The physical previous
record is the ragged synthetic tear already used for join recall. The
language-quality fixture records physical admission and stores no
physical score, so this comparison freezes physical score ``0.0`` on
both admitted joins before scoring.

The fused sort does not read ``labels.json``. This writer snapshots
both label files before scoring, scores the frozen pair, then checks
that those bytes are unchanged. Solver paths never read the
BenchmarkLabel store.

The claim is ``synthetic-fixture result``. ``Q-SCI-15`` still blocks
an accuracy claim on a real manuscript. Rank joins stays on the
physical channel.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from prw.declared_weighted_sum import (
    ALGORITHM_NAME,
    ALGORITHM_VERSION,
    WEIGHT_LANGUAGE,
    WEIGHT_PHYSICAL,
    FusedHypothesis,
    FusedRequest,
    declared_parameters,
    fused_record_payload,
    require_canonical_weights,
    run_declared_weighted_sum,
)
from prw.identity import ABSENT, canonical_json_bytes, hash_value, write_new_file
from prw.language import LanguageScoreLog, language_request_from_mapping
from prw.provenance import ProvenanceEnvelope
from prw.synthetic_language_quality import (
    ALGORITHM_NAME as QUALITY_FIXTURE_NAME,
)
from prw.synthetic_language_quality import (
    ALGORITHM_VERSION as QUALITY_FIXTURE_VERSION,
)
from prw.synthetic_language_quality import (
    ALTERNATIVE_HYPOTHESIS_ID,
    KNOWN_HYPOTHESIS_ID,
    PHYSICAL_RUN_ID,
    SOURCE_HASH,
    load_language_quality_request,
    require_label_rows,
)
from prw.synthetic_tear import require_fixture_destination

_NO_PREVIOUS = "No previous declared-weighted-sum comparison exists."
_REPORT_DIRECTORY = "declared_sum"
_REPORT_PREFIX = "declared-sum-"
_CLAIM = "synthetic-fixture result"
_METRIC = "declared_weighted_sum_order"
_DOES_NOT_MEASURE = (
    "Join recall on the physical channel. Language-score quality. "
    "Accuracy on a real manuscript."
)
_LIMITS = ("Q-SCI-15",)
_RECORDED_AT = "2020-01-01T00:00:00Z"
_FORBIDDEN_PATH_PARTS = frozenset({"data", "scans", "real_data"})
# Frozen before scoring. The language-quality fixture stores no physical score.
COMPARISON_PHYSICAL_SCORE = 0.0
RAGGED_FIXTURE_NAME = "synthetic_tear"
RAGGED_FIXTURE_VERSION = "1"


def write_declared_sum_comparison(
    quality_benchmarks: Path,
    ragged_benchmarks: Path,
    *,
    code_version: str,
) -> Path:
    """Score the frozen pair and write one fused-sort comparison.

    Both ``labels.json`` files are snapshotted before scoring. The fused
    sort and the language scorer do not open those files. After scoring,
    this writer reads the label files and refuses a changed freeze.
    """
    if not isinstance(code_version, str) or code_version == "":
        raise ValueError("code_version is required.")
    quality = _directory(quality_benchmarks, "language-quality")
    ragged = _directory(ragged_benchmarks, "ragged")
    quality_labels = quality / "labels.json"
    quality_provenance = quality / "provenance.json"
    ragged_labels = ragged / "labels.json"
    quality_label_bytes = _read_file(
        quality_labels,
        "A language-quality fixture stores labels.json.",
    )
    quality_provenance_bytes = _read_file(
        quality_provenance,
        "A language-quality fixture stores provenance.json.",
    )
    ragged_label_bytes = _read_file(
        ragged_labels,
        "A ragged fixture stores labels.json.",
    )
    request_mapping = load_language_quality_request(quality)
    language_request = language_request_from_mapping(request_mapping)
    scored = LanguageScoreLog().score(
        language_request,
        code_version=code_version,
        recorded_at=_RECORDED_AT,
    )
    language_by_id = {item.hypothesis_id: item.score.value for item in scored.joins}
    fused_request = FusedRequest(
        source_hashes=(SOURCE_HASH,),
        run_id=PHYSICAL_RUN_ID,
        hypothesis_type="join",
        hypotheses=(
            FusedHypothesis(
                hypothesis_id=KNOWN_HYPOTHESIS_ID,
                physical_score=COMPARISON_PHYSICAL_SCORE,
                language_score=_language_count(language_by_id.get(KNOWN_HYPOTHESIS_ID)),
                physical_outcome="admitted",
            ),
            FusedHypothesis(
                hypothesis_id=ALTERNATIVE_HYPOTHESIS_ID,
                physical_score=COMPARISON_PHYSICAL_SCORE,
                language_score=_language_count(
                    language_by_id.get(ALTERNATIVE_HYPOTHESIS_ID)
                ),
                physical_outcome="admitted",
            ),
        ),
    )
    fused = run_declared_weighted_sum(
        fused_request,
        code_version=code_version,
        recorded_at=_RECORDED_AT,
    )
    require_canonical_weights(fused.run.provenance.parameter_blob)
    if quality_labels.read_bytes() != quality_label_bytes:
        raise ValueError("Overwriting labels.json is refused.")
    if quality_provenance.read_bytes() != quality_provenance_bytes:
        raise ValueError("Overwriting provenance.json is refused.")
    if ragged_labels.read_bytes() != ragged_label_bytes:
        raise ValueError("Overwriting labels.json is refused.")
    require_label_rows(json.loads(quality_label_bytes))
    envelope = fused.run.provenance
    _require_envelope(envelope)
    report_dir = quality / _REPORT_DIRECTORY
    previous = _previous_report(report_dir)
    payload = fused_record_payload(fused)
    physical_order = sorted(
        (KNOWN_HYPOTHESIS_ID, ALTERNATIVE_HYPOTHESIS_ID),
        key=lambda item: item.bytes,
    )
    fused_ids = [row.hypothesis_id for row in fused.joins]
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
        "quality_fixture_name": QUALITY_FIXTURE_NAME,
        "quality_fixture_version": QUALITY_FIXTURE_VERSION,
        "quality_freeze_identifier": hash_value(quality_label_bytes),
        "ragged_fixture_name": RAGGED_FIXTURE_NAME,
        "ragged_fixture_version": RAGGED_FIXTURE_VERSION,
        "ragged_freeze_identifier": hash_value(ragged_label_bytes),
        "comparison_physical_score": COMPARISON_PHYSICAL_SCORE,
        "weight_physical": WEIGHT_PHYSICAL,
        "weight_language": WEIGHT_LANGUAGE,
        "declared_parameters": declared_parameters(),
        "metric": _METRIC,
        "claim": _CLAIM,
        "l_max": fused.l_max,
        "fused_order": [str(item) for item in fused_ids],
        "physical_order": [str(item) for item in physical_order],
        "joins": payload["joins"],
        "rank_joins_channel": "physical",
        "does_not_measure": _DOES_NOT_MEASURE,
        "limiting_questions": list(_LIMITS),
        "pass_threshold": ABSENT,
        "previous_report": ABSENT if previous is None else previous.name,
        "previous_report_statement": (
            _NO_PREVIOUS
            if previous is None
            else f"The previous declared-weighted-sum comparison is {previous.name}."
        ),
    }
    if previous is not None:
        body["previous_fused_order"] = _previous_fused_order(previous)
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / _report_name(_next_index(report_dir))
    if path.name == "labels.json":
        raise ValueError("Overwriting labels.json is refused.")
    try:
        write_new_file(path, canonical_json_bytes(body))
    except ValueError as exc:
        raise ValueError("A declared-weighted-sum comparison is a new file.") from exc
    if quality_labels.read_bytes() != quality_label_bytes:
        raise ValueError("Overwriting labels.json is refused.")
    if quality_provenance.read_bytes() != quality_provenance_bytes:
        raise ValueError("Overwriting provenance.json is refused.")
    if ragged_labels.read_bytes() != ragged_label_bytes:
        raise ValueError("Overwriting labels.json is refused.")
    return path


def _language_count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("A language score is a code-point count.")
    return value


def _directory(path: Path, label: str) -> Path:
    if not isinstance(path, Path):
        raise TypeError(
            f"A declared-weighted-sum comparison reads a {label} benchmarks directory."
        )
    if any(part in _FORBIDDEN_PATH_PARTS for part in path.parts):
        raise ValueError(
            "A declared-weighted-sum comparison does not use a real-corpus path."
        )
    if path.name == "labels.json":
        raise ValueError("Overwriting labels.json is refused.")
    destination = require_fixture_destination(path)
    if destination.is_file():
        raise ValueError(
            f"A declared-weighted-sum comparison reads a {label} benchmarks directory."
        )
    return destination


def _read_file(path: Path, message: str) -> bytes:
    if not path.is_file():
        raise ValueError(message)
    return path.read_bytes()


def _require_envelope(envelope: object) -> None:
    if not isinstance(envelope, ProvenanceEnvelope):
        raise TypeError("The comparison copies the fused-sort envelope.")
    if envelope.algorithm_name != ALGORITHM_NAME:
        raise ValueError("The comparison copies declared_weighted_sum.")
    if envelope.algorithm_version != ALGORITHM_VERSION:
        raise ValueError("The fused-sort algorithm version is 1.")
    if envelope.model_hash != ABSENT or envelope.random_seed is not None:
        raise ValueError("The fused sort omits a model and a random seed.")
    if envelope.decoder_name != ABSENT or envelope.decoder_version != ABSENT:
        raise ValueError("The fused sort reads no image.")
    if envelope.source_hashes != (SOURCE_HASH,):
        raise ValueError("The comparison cites the frozen source hash.")
    parameters = json.loads(envelope.parameter_blob)
    if not isinstance(parameters, dict):
        raise ValueError("The fused-sort parameter blob is a JSON object.")
    if parameters.get("weight_physical") != WEIGHT_PHYSICAL:
        raise ValueError("Fusion weights stay fixed before scoring.")
    if parameters.get("weight_language") != WEIGHT_LANGUAGE:
        raise ValueError("Fusion weights stay fixed before scoring.")
    if "htr" in parameters or "weight_htr" in parameters:
        raise ValueError("The fused-sort parameter blob omits htr.")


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


def _previous_fused_order(path: Path) -> list[str]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("A declared-weighted-sum comparison lists the fused order.")
    values = loaded.get("fused_order")
    if not isinstance(values, list) or len(values) == 0:
        raise ValueError("A declared-weighted-sum comparison lists the fused order.")
    copied: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError(
                "A declared-weighted-sum comparison lists the fused order."
            )
        copied.append(value)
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
