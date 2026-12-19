"""Language-score quality on the frozen synthetic reading pair.

The unit is the language-score quality unit in ``docs/EVALUATION.md``:
the fraction of evaluation items on which the ``language`` channel ranks
a known reading above a stated alternative. A tie counts as a miss. Rank
ties on the language channel break by hypothesis id. That tie break does
not rank the known reading above the alternative.

The report writes that fraction. It writes no character error rate, no
edit distance, and no perplexity. ``eligible_nfc_code_point_count`` is
the language score. It is not this fraction. The claim is
``synthetic-fixture result``. ``Q-SCI-15`` still blocks an accuracy claim
on a real manuscript.

The language scorer reads ``language_request.json``. It does not open
``labels.json``. This writer snapshots ``labels.json`` and
``provenance.json`` before scoring, scores the frozen pair, then reads
``labels.json`` and checks that those bytes are unchanged.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from prw.identity import ABSENT, canonical_json_bytes, hash_value, write_new_file
from prw.language import (
    ALGORITHM_NAME,
    ALGORITHM_VERSION,
    SCORE_NAME,
    LanguageScoreLog,
    LanguageScoreRun,
    language_request_from_mapping,
)
from prw.provenance import ProvenanceEnvelope
from prw.synthetic_language_quality import (
    ALGORITHM_NAME as FIXTURE_NAME,
)
from prw.synthetic_language_quality import (
    ALGORITHM_VERSION as FIXTURE_VERSION,
)
from prw.synthetic_language_quality import (
    LABEL_KIND,
    METRIC_UNIT,
    SOURCE_HASH,
    load_language_quality_request,
    require_label_rows,
)
from prw.synthetic_tear import require_fixture_destination

_NO_PREVIOUS = "No previous language-score quality report exists."
_REPORT_DIRECTORY = "language_quality"
_REPORT_PREFIX = "language-quality-"
_CLAIM = "synthetic-fixture result"
_METRIC = "language_score_quality"
_DOES_NOT_MEASURE = (
    "Character error rate. Perplexity is not this metric and is not "
    "reported as accuracy."
)
_LIMITS = ("Q-SCI-15",)
_RECORDED_AT = "2020-01-01T00:00:00Z"
_FORBIDDEN_PATH_PARTS = frozenset({"data", "scans", "real_data"})
_FORBIDDEN_REPORT_KEYS = (
    "character_error_rate",
    "edit_distance",
    "perplexity",
)


def known_reading_ranks_above(
    known_score: int | None,
    alternative_score: int | None,
) -> bool:
    """Return whether the known reading has the strictly higher language score.

    A missing score is a miss. A tie is a miss. Hypothesis-id order does
    not turn a tie into a success.
    """
    if known_score is None or alternative_score is None:
        return False
    if isinstance(known_score, bool) or isinstance(alternative_score, bool):
        raise TypeError("A language score is a code-point count.")
    if not isinstance(known_score, int) or not isinstance(alternative_score, int):
        raise TypeError("A language score is a code-point count.")
    return known_score > alternative_score


def write_language_quality(
    benchmarks_dir: Path,
    *,
    code_version: str,
) -> Path:
    """Score the frozen pair and write one language-score quality report.

    ``labels.json`` and ``provenance.json`` are snapshotted before scoring.
    The language scorer does not read those files. After scoring, this
    writer reads ``labels.json`` and refuses a changed freeze.
    """
    if not isinstance(code_version, str) or code_version == "":
        raise ValueError("code_version is required.")
    benchmarks = _directory(benchmarks_dir)
    label_path = benchmarks / "labels.json"
    provenance_path = benchmarks / "provenance.json"
    label_bytes = _read_file(
        label_path, "A label file with no language_reading_pair row is refused."
    )
    provenance_bytes = _read_file(
        provenance_path, "A language-quality fixture stores provenance.json."
    )
    request_mapping = load_language_quality_request(benchmarks)
    request = language_request_from_mapping(request_mapping)
    scored = LanguageScoreLog().score(
        request,
        code_version=code_version,
        recorded_at=_RECORDED_AT,
    )
    if label_path.read_bytes() != label_bytes:
        raise ValueError("Overwriting labels.json is refused.")
    if provenance_path.read_bytes() != provenance_bytes:
        raise ValueError("Overwriting provenance.json is refused.")
    rows = _label_rows(label_path.read_bytes())
    item_list = _item_list(rows, scored)
    success_count = sum(1 for item in item_list if item["known_ranks_above"] is True)
    item_count = len(item_list)
    if item_count < 1:
        raise ValueError("A language-score quality report lists every evaluation item.")
    envelope = scored.run.provenance
    _require_envelope(envelope)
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
        "fixture_name": FIXTURE_NAME,
        "fixture_version": FIXTURE_VERSION,
        "freeze_identifier": hash_value(label_bytes),
        "reference": f"frozen kind: {LABEL_KIND} row",
        "metric": _METRIC,
        "unit": METRIC_UNIT,
        "score_name": SCORE_NAME,
        "claim": _CLAIM,
        "evaluation_item_count": item_count,
        "success_count": success_count,
        "language_score_quality": success_count / item_count,
        "item_list": item_list,
        "does_not_measure": _DOES_NOT_MEASURE,
        "limiting_questions": list(_LIMITS),
        "pass_threshold": ABSENT,
        "previous_report": ABSENT if previous is None else previous.name,
        "previous_report_statement": (
            _NO_PREVIOUS
            if previous is None
            else f"The previous language-score quality report is {previous.name}."
        ),
    }
    for banned in _FORBIDDEN_REPORT_KEYS:
        if banned in body:
            raise ValueError("The language-score quality report writes the fraction.")
    if previous is not None:
        body["previous_item_list"] = _previous_item_list(previous)
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / _report_name(_next_index(report_dir))
    if path.name == "labels.json":
        raise ValueError("Overwriting labels.json is refused.")
    try:
        write_new_file(path, canonical_json_bytes(body))
    except ValueError as exc:
        raise ValueError("A language-score quality report is a new file.") from exc
    if label_path.read_bytes() != label_bytes:
        raise ValueError("Overwriting labels.json is refused.")
    if provenance_path.read_bytes() != provenance_bytes:
        raise ValueError("Overwriting provenance.json is refused.")
    return path


def _directory(path: Path) -> Path:
    if not isinstance(path, Path):
        raise TypeError(
            "A language-score quality report is written under a benchmarks directory."
        )
    if any(part in _FORBIDDEN_PATH_PARTS for part in path.parts):
        raise ValueError(
            "A language-score quality report does not use a real-corpus path."
        )
    if path.name == "labels.json":
        raise ValueError("Overwriting labels.json is refused.")
    destination = require_fixture_destination(path)
    if destination.is_file():
        raise ValueError(
            "A language-score quality report is written under a benchmarks directory."
        )
    return destination


def _read_file(path: Path, message: str) -> bytes:
    if not path.is_file():
        raise ValueError(message)
    return path.read_bytes()


def _require_envelope(envelope: object) -> None:
    if not isinstance(envelope, ProvenanceEnvelope):
        raise TypeError("The report copies the language-scoring envelope.")
    if envelope.algorithm_name != ALGORITHM_NAME:
        raise ValueError("The report copies admitted_reading_language.")
    if envelope.algorithm_version != ALGORITHM_VERSION:
        raise ValueError("The language algorithm version is 1.")
    if envelope.model_hash != ABSENT or envelope.random_seed is not None:
        raise ValueError("Language scoring omits a model and a random seed.")
    if envelope.decoder_name != ABSENT or envelope.decoder_version != ABSENT:
        raise ValueError("Language scoring reads no image.")
    if envelope.source_hashes != (SOURCE_HASH,):
        raise ValueError("The report cites the frozen source hash.")
    parameters = json.loads(envelope.parameter_blob)
    if not isinstance(parameters, dict) or parameters.get("score") != SCORE_NAME:
        raise ValueError("The parameter blob names eligible_nfc_code_point_count.")


def _label_rows(label_bytes: bytes) -> tuple[dict[str, Any], ...]:
    try:
        loaded = json.loads(label_bytes)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            "A label file with no language_reading_pair row is refused."
        ) from exc
    if not isinstance(loaded, list):
        raise ValueError("A label file with no language_reading_pair row is refused.")
    return require_label_rows(loaded)


def _item_list(
    rows: Sequence[Mapping[str, Any]],
    scored: LanguageScoreRun,
) -> list[dict[str, Any]]:
    scores: dict[uuid.UUID, int] = {}
    for item in (*scored.joins, *scored.assemblies):
        value = item.score.value
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("A language score is a code-point count.")
        scores[item.hypothesis_id] = value
    listed: list[dict[str, Any]] = []
    for row in rows:
        known_id = uuid.UUID(str(row["known_hypothesis_id"]))
        alternative_id = uuid.UUID(str(row["alternative_hypothesis_id"]))
        known_score = scores.get(known_id)
        alternative_score = scores.get(alternative_id)
        ranked = known_reading_ranks_above(known_score, alternative_score)
        listed.append(
            {
                "alternative_hypothesis_id": str(alternative_id),
                "alternative_language_score": (
                    ABSENT if alternative_score is None else alternative_score
                ),
                "alternative_text": row["alternative_text"],
                "evaluation_item_id": row["evaluation_item_id"],
                "known_hypothesis_id": str(known_id),
                "known_language_score": ABSENT if known_score is None else known_score,
                "known_ranks_above": ranked,
                "known_reading": row["known_reading"],
                "known_text": row["known_text"],
                "label_id": row["id"],
            }
        )
    return listed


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


def _previous_item_list(path: Path) -> list[dict[str, Any]]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("A language-score quality report lists every evaluation item.")
    values = loaded.get("item_list")
    if not isinstance(values, list) or len(values) == 0:
        raise ValueError("A language-score quality report lists every evaluation item.")
    copied: list[dict[str, Any]] = []
    for value in values:
        if not isinstance(value, dict):
            raise ValueError(
                "A language-score quality report lists every evaluation item."
            )
        copied.append(dict(value))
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
