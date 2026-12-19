"""Declared weighted sum of the physical and language channels.

Presentation sort ``declared_weighted_sum`` version ``1``. The fused
value is a sort key. It is not stored on the join or the assembly. The
join row keeps its stored ``physical`` score. The join id still hashes
that physical score.

Channels stay separately stored. This module writes no ``htr`` score
and records no ``htr`` weight. Kraken confidence is not an ``htr``
score. Rank stays inside one run and one hypothesis type. Readings
stay unranked.

Inside one run and one hypothesis type, a hypothesis enters the fused
list only when it has both a ``physical`` score and a ``language``
score. A physical exclusion stays excluded. A hypothesis with a
physical score and no language score stays out of the fused list.

``n_physical`` is the physical value. ``L_max`` is the maximum language
score among hypotheses of that type in that run. ``n_language`` is
``language_value / L_max`` when ``L_max`` is greater than 0, else 0.
``fused`` is ``1.0 * n_physical + 0.25 * n_language``.

``weight_physical`` is ``1.0``. ``weight_language`` is ``0.25``.
``normalization_physical`` is identity. ``normalization_language``
divides by ``L_max``. Those weights are fixed before scoring. They
were not fit on an evaluation set.

The fused list is a separate sort. ``prw rank``, ``prw-review``, and
``prw-workbench`` Rank joins stay on the physical channel.

These records are internal. They are not a stable public API, and they
do not write a project directory.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from prw.identity import ABSENT, canonical_json, require_hash
from prw.provenance import AlgorithmRun, ProvenanceEnvelope

ALGORITHM_NAME = "declared_weighted_sum"
ALGORITHM_VERSION = "1"
WEIGHT_PHYSICAL = 1.0
WEIGHT_LANGUAGE = 0.25
NORMALIZATION_PHYSICAL = "identity"
NORMALIZATION_LANGUAGE = "divide_by_l_max"
_FORBIDDEN_PATH_PARTS = frozenset({"data", "scans", "real_data"})
_REQUEST_KEYS = frozenset({"source_hashes", "run_id", "hypothesis_type", "hypotheses"})
_HYPOTHESIS_KEYS = frozenset({"hypothesis_id"})
_OPTIONAL_HYPOTHESIS_KEYS = frozenset(
    {"physical_score", "language_score", "physical_outcome", "htr_score"}
)
type HypothesisType = Literal["join", "assembly"]
type PhysicalOutcome = Literal["admitted", "excluded"]


def declared_parameters() -> dict[str, Any]:
    """Return the frozen fusion parameters. ``htr`` is omitted."""
    return {
        "algorithm_name": ALGORITHM_NAME,
        "algorithm_version": ALGORITHM_VERSION,
        "normalization_language": NORMALIZATION_LANGUAGE,
        "normalization_physical": NORMALIZATION_PHYSICAL,
        "weight_language": WEIGHT_LANGUAGE,
        "weight_physical": WEIGHT_PHYSICAL,
    }


def _require_uuid(value: object, label: str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        raise ValueError(f"{label} is a UUID.")
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ValueError(f"{label} is a UUID.") from exc


def _hypothesis_type(value: object) -> HypothesisType:
    if value == "join":
        return "join"
    if value == "assembly":
        return "assembly"
    if value == "reading":
        raise ValueError("Readings stay unranked.")
    raise ValueError("A fused sort is one hypothesis type, join or assembly.")


def _physical_outcome(value: object) -> PhysicalOutcome:
    if value == "admitted":
        return "admitted"
    if value == "excluded":
        return "excluded"
    raise ValueError("A physical outcome is admitted or excluded.")


def _finite_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{label} is a finite number.")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} is a finite number.")
    return number


def _language_score(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("A language score is a code-point count.")
    if value < 0:
        raise ValueError("A language score is a code-point count.")
    return value


def _source_hashes(values: Sequence[object]) -> tuple[str, ...]:
    if isinstance(values, str | bytes) or not isinstance(values, Sequence):
        raise TypeError("source_hashes is a sequence of sha256: digests.")
    stored: list[str] = []
    for item in values:
        if not isinstance(item, str):
            raise TypeError("A source hash is a sha256: digest.")
        checked = require_hash(item)
        if checked == ABSENT:
            raise ValueError("A source hash is a sha256: digest.")
        stored.append(checked)
    hashes = tuple(stored)
    if hashes != tuple(sorted(set(hashes))):
        raise ValueError("Source hashes are sorted, unique sha256: digests.")
    if not hashes:
        raise ValueError("A fused sort cites at least one source hash.")
    return hashes


@dataclass(frozen=True, slots=True)
class FusedHypothesis:
    """One join or assembly offered to the fused sort.

    ``physical_score`` and ``language_score`` stay the stored channel
    values. A missing score is ``None``. An ``htr`` score is refused.
    """

    hypothesis_id: uuid.UUID
    physical_score: float | None
    language_score: int | None
    physical_outcome: PhysicalOutcome

    def __post_init__(self) -> None:
        _require_uuid(self.hypothesis_id, "hypothesis_id")
        if self.physical_score is not None:
            _finite_number(self.physical_score, "A physical score")
        if self.language_score is not None:
            _language_score(self.language_score)
        _physical_outcome(self.physical_outcome)


@dataclass(frozen=True, slots=True)
class FusedRequest:
    """Inputs of one fused sort. Weights are not caller-supplied."""

    source_hashes: tuple[str, ...]
    run_id: uuid.UUID
    hypothesis_type: HypothesisType
    hypotheses: tuple[FusedHypothesis, ...]

    def __post_init__(self) -> None:
        if self.source_hashes != _source_hashes(self.source_hashes):
            raise ValueError("Source hashes are sorted, unique sha256: digests.")
        _require_uuid(self.run_id, "run_id")
        _hypothesis_type(self.hypothesis_type)
        if isinstance(self.hypotheses, str | bytes):
            raise TypeError("hypotheses is a sequence of fused hypotheses.")
        seen: set[uuid.UUID] = set()
        for item in self.hypotheses:
            if not isinstance(item, FusedHypothesis):
                raise TypeError("hypotheses entries are FusedHypothesis records.")
            if item.hypothesis_id in seen:
                raise ValueError("A hypothesis is offered once.")
            seen.add(item.hypothesis_id)


@dataclass(frozen=True, slots=True)
class FusedRow:
    """One fused-list row. The stored channel scores are copied, not rewritten."""

    hypothesis_id: uuid.UUID
    hypothesis_type: HypothesisType
    physical_score: float
    language_score: int
    n_physical: float
    n_language: float
    fused: float
    l_max: int


@dataclass(frozen=True, slots=True)
class FusedRun:
    """One completed fused sort. Joins and assemblies stay in separate lists."""

    run: AlgorithmRun
    hypothesis_type: HypothesisType
    l_max: int
    joins: tuple[FusedRow, ...]
    assemblies: tuple[FusedRow, ...]


def language_maximum(hypotheses: Sequence[FusedHypothesis]) -> int:
    """Return ``L_max`` among language scores of this type in this run."""
    scores = [
        item.language_score for item in hypotheses if item.language_score is not None
    ]
    if not scores:
        return 0
    return max(scores)


def fused_value(
    physical_score: float,
    language_score: int,
    l_max: int,
) -> tuple[float, float, float]:
    """Return ``n_physical``, ``n_language``, and the fused sort key."""
    n_physical = float(physical_score)
    n_language = language_score / l_max if l_max > 0 else 0.0
    fused = WEIGHT_PHYSICAL * n_physical + WEIGHT_LANGUAGE * n_language
    return n_physical, n_language, fused


def fused_rows(
    request: FusedRequest,
) -> tuple[int, tuple[FusedRow, ...]]:
    """Return ``L_max`` and the fused order for one request.

    A physical exclusion stays out. A row that lacks either channel
    stays out. Equal fused values break by hypothesis id, ascending
    bytewise. The call writes nothing onto a join or an assembly.
    """
    if not isinstance(request, FusedRequest):
        raise TypeError("The fused sort reads a FusedRequest.")
    l_max = language_maximum(request.hypotheses)
    eligible: list[FusedRow] = []
    for item in request.hypotheses:
        if item.physical_outcome == "excluded":
            continue
        if item.physical_score is None or item.language_score is None:
            continue
        n_physical, n_language, fused = fused_value(
            item.physical_score,
            item.language_score,
            l_max,
        )
        eligible.append(
            FusedRow(
                hypothesis_id=item.hypothesis_id,
                hypothesis_type=request.hypothesis_type,
                physical_score=float(item.physical_score),
                language_score=item.language_score,
                n_physical=n_physical,
                n_language=n_language,
                fused=fused,
                l_max=l_max,
            )
        )
    eligible.sort(key=lambda row: (-row.fused, row.hypothesis_id.bytes))
    return l_max, tuple(eligible)


def fused_envelope(
    request: FusedRequest,
    *,
    code_version: str,
) -> ProvenanceEnvelope:
    """Build the fused-sort envelope. ``random_seed`` is omitted."""
    if not isinstance(code_version, str) or code_version == "":
        raise ValueError("code_version is required.")
    parameters = declared_parameters()
    parameters["hypothesis_type"] = request.hypothesis_type
    parameters["run_id"] = str(request.run_id)
    return ProvenanceEnvelope.create(
        source_hashes=request.source_hashes,
        parameters=parameters,
        algorithm_name=ALGORITHM_NAME,
        algorithm_version=ALGORITHM_VERSION,
        code_version=code_version,
        decoder_name=ABSENT,
        decoder_version=ABSENT,
        model_hash=ABSENT,
    )


def run_declared_weighted_sum(
    request: FusedRequest,
    *,
    code_version: str,
    recorded_at: str,
) -> FusedRun:
    """Compute the fused sort and record one completed run."""
    envelope = fused_envelope(request, code_version=code_version)
    completed = AlgorithmRun.create(
        envelope,
        status="completed",
        started_at=recorded_at,
    )
    l_max, rows = fused_rows(request)
    if request.hypothesis_type == "join":
        joins = rows
        assemblies: tuple[FusedRow, ...] = ()
    else:
        joins = ()
        assemblies = rows
    return FusedRun(
        run=completed,
        hypothesis_type=request.hypothesis_type,
        l_max=l_max,
        joins=joins,
        assemblies=assemblies,
    )


def fused_request_from_mapping(payload: object) -> FusedRequest:
    """Parse one fused-sort request. Mixed types and readings are refused."""
    mapping = _mapping_keys(
        payload,
        required=_REQUEST_KEYS,
        optional=frozenset(),
        label="A fused-sort request",
    )
    raw_hashes = mapping["source_hashes"]
    if isinstance(raw_hashes, str | bytes) or not isinstance(raw_hashes, Sequence):
        raise TypeError("source_hashes is a sequence of sha256: digests.")
    hypotheses_raw = mapping["hypotheses"]
    if isinstance(hypotheses_raw, str | bytes) or not isinstance(
        hypotheses_raw, Sequence
    ):
        raise TypeError("hypotheses is a sequence.")
    hypotheses = tuple(_hypothesis_from_mapping(item) for item in hypotheses_raw)
    return FusedRequest(
        source_hashes=_source_hashes(tuple(raw_hashes)),
        run_id=_require_uuid(mapping["run_id"], "run_id"),
        hypothesis_type=_hypothesis_type(mapping["hypothesis_type"]),
        hypotheses=hypotheses,
    )


def load_fused_input(path: Path) -> FusedRequest:
    """Read one JSON request. A corpus path, a TIFF, or labels.json is refused."""
    if not isinstance(path, Path):
        raise TypeError("The fused-sort input is a path.")
    if any(part in _FORBIDDEN_PATH_PARTS for part in path.parts):
        raise ValueError("The fused sort does not read a real-corpus path.")
    if path.suffix.lower() in {".tif", ".tiff"}:
        raise ValueError("The fused sort does not read a TIFF.")
    if path.name == "labels.json":
        raise ValueError("The fused sort does not read labels.json.")
    if not path.is_file():
        raise ValueError("The fused-sort input is a JSON file.")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("The fused-sort input is a JSON object.") from exc
    return fused_request_from_mapping(payload)


def _hypothesis_from_mapping(value: object) -> FusedHypothesis:
    mapping = _mapping_keys(
        value,
        required=_HYPOTHESIS_KEYS,
        optional=_OPTIONAL_HYPOTHESIS_KEYS,
        label="A fused-sort hypothesis",
    )
    if "htr_score" in mapping:
        raise ValueError("The fused sort writes no htr score.")
    physical = mapping.get("physical_score")
    language = mapping.get("language_score")
    outcome_raw = mapping.get("physical_outcome", "admitted")
    return FusedHypothesis(
        hypothesis_id=_require_uuid(mapping["hypothesis_id"], "hypothesis_id"),
        physical_score=(
            None if physical is None else _finite_number(physical, "A physical score")
        ),
        language_score=None if language is None else _language_score(language),
        physical_outcome=_physical_outcome(outcome_raw),
    )


def _mapping_keys(
    value: object,
    *,
    required: frozenset[str],
    optional: frozenset[str],
    label: str,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} is a JSON object.")
    stored: dict[str, Any] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise ValueError(f"{label} is a JSON object.")
        stored[key] = item
    missing = required - stored.keys()
    extra = stored.keys() - required - optional
    if missing:
        raise ValueError(f"{label} is missing {sorted(missing)[0]}.")
    if extra:
        raise ValueError(f"{label} has an unknown field.")
    return stored


def fused_record_payload(result: FusedRun) -> dict[str, Any]:
    """Return the CLI object for one fused sort."""

    def row(item: FusedRow) -> dict[str, Any]:
        return {
            "fused": item.fused,
            "hypothesis_id": item.hypothesis_id,
            "hypothesis_type": item.hypothesis_type,
            "l_max": item.l_max,
            "language_score": item.language_score,
            "n_language": item.n_language,
            "n_physical": item.n_physical,
            "physical_score": item.physical_score,
        }

    envelope = result.run.provenance.content_mapping()
    envelope["id"] = result.run.provenance.id
    parameters = json.loads(result.run.provenance.parameter_blob)
    if "htr" in parameters or "weight_htr" in parameters:
        raise ValueError("The fused-sort parameter blob omits htr.")
    return {
        "assemblies": [row(item) for item in result.assemblies],
        "envelope": envelope,
        "hypothesis_type": result.hypothesis_type,
        "joins": [row(item) for item in result.joins],
        "l_max": result.l_max,
        "record": "declared_weighted_sum",
        "run_id": result.run.id,
        "status": result.run.status,
        "weights": {
            "normalization_language": NORMALIZATION_LANGUAGE,
            "normalization_physical": NORMALIZATION_PHYSICAL,
            "weight_language": WEIGHT_LANGUAGE,
            "weight_physical": WEIGHT_PHYSICAL,
        },
    }


def require_canonical_weights(blob: str) -> None:
    """Refuse a parameter blob whose weights differ from the frozen values."""
    loaded = json.loads(blob)
    if not isinstance(loaded, dict):
        raise ValueError("The fused-sort parameter blob is a JSON object.")
    expected = declared_parameters()
    for key, value in expected.items():
        if loaded.get(key) != value:
            raise ValueError("Fusion weights stay fixed before scoring.")
    if canonical_json(expected) != canonical_json(
        {key: loaded[key] for key in expected}
    ):
        raise ValueError("Fusion weights stay fixed before scoring.")
