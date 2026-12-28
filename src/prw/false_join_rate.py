"""False-join rate at a predeclared K against frozen synthetic join labels.

See the false-join-rate section of ``docs/EVALUATION.md``
(``#false-join-rate-at-k``). The metric is the fraction of the
physical-channel top K join hypotheses whose unordered fragment-id pair,
after the caller-supplied correspondence, is not a frozen ``kind: join``
row. Recall counts known joins that were found. This metric counts
proposed joins that are not known joins. The two have different
denominators and are not 1 minus each other.

K is the caller's integer. It is recorded before any label is treated as a
comparison target. This module has no function that chooses K from the
scored joins. When fewer than K candidates exist, the candidates that
exist form the denominator and that count is recorded. When no candidate
exists the rate is undefined and the report records that fact instead of a
number.

A tie at the cutoff is resolved only by the existing tie-break: physical
score descending, then content-derived join id ascending bytewise. The
caller passes the already-ordered sequence from ``physical_join_order``.
This module does not re-sort and applies no additional tie inclusion. The
report records the tie rule.

A caller-supplied correspondence maps a project fragment id to a fixture
fragment id. That correspondence is recorded in the report and is not
written into ``labels.json``. A hypothesis whose fragment id is absent
from the correspondence does not match a label and counts as a false join
for the rate but is listed with its own status.

The report copies algorithm name ``pairwise_rigid_join``, the parameter
hash, ``code_version``, ``model_hash`` ``absent``, the source hashes, and
the absence of ``random_seed`` from the cited join envelope. It does not
invent a second envelope. The freeze identifier is the ``sha256:`` digest
of the label-file bytes. Placement and page rows are not scored. The
writer does not open TIFF bytes and does not modify ``labels.json`` or
``provenance.json``. The metric does not measure a historical join on real
parchment. ``Q-SCI-15`` stays open.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from prw.identity import ABSENT, canonical_json_bytes, hash_value, write_new_file
from prw.joins import JoinHypothesis
from prw.provenance import ProvenanceEnvelope
from prw.synthetic_tear import require_fixture_destination

_ALGORITHM_NAME = "pairwise_rigid_join"
_ALGORITHM_VERSIONS = frozenset({"2", "3", "4"})
_NO_PREVIOUS = "No previous false-join-rate report exists."
_REPORT_DIRECTORY = "false_join_rate"
_REPORT_PREFIX = "false-join-rate-"
_DOES_NOT_MEASURE = "a historical join on real parchment"
_REFERENCE = "frozen kind: join row"
_TIE_RULE = "physical score descending, then content-derived join id ascending bytewise"
_FROZEN = "frozen_join"
_NOT_FROZEN = "not_frozen_join"
_NO_CORRESPONDENCE = "no_correspondence"


def write_false_join_rate(
    benchmarks_dir: Path,
    *,
    envelope: ProvenanceEnvelope,
    ranked_joins: Sequence[JoinHypothesis],
    k: int,
    correspondence: Mapping[uuid.UUID, uuid.UUID],
) -> Path:
    """Write one false-join-rate report under ``benchmarks_dir``.

    ``k`` is the caller's integer, greater than or equal to 1.
    ``ranked_joins`` is the physical order from join rank: the top K rows
    are the prefix of that sequence. ``correspondence`` maps project
    fragment ids to fixture fragment ids. See the false-join-rate section
    of ``docs/EVALUATION.md``. The reference is a frozen ``kind: join``
    row. The metric does not measure a historical join on real parchment.
    The first report states that no previous false-join-rate report exists.
    A later report names the previous file, copies that file's join list,
    and leaves that file unchanged.
    """
    recorded_k = _require_k(k)
    _require_join_envelope(envelope)
    ranked = _ranked_joins(ranked_joins, envelope)
    mapped = _correspondence(correspondence)
    destination = _destination(benchmarks_dir)
    label_path = destination / "labels.json"
    label_bytes = _label_bytes(label_path)
    frozen_pairs = _frozen_pairs(label_bytes)
    top = ranked[:recorded_k]
    join_list = _join_list(top, frozen_pairs, dict(mapped))
    denominator = len(top)
    false_count = sum(
        1 for entry in join_list if entry["status"] in {_NOT_FROZEN, _NO_CORRESPONDENCE}
    )
    report_dir = destination / _REPORT_DIRECTORY
    previous = _previous_report(report_dir)
    body: dict[str, Any] = {
        "algorithm_name": envelope.algorithm_name,
        "algorithm_version": envelope.algorithm_version,
        "parameter_hash": envelope.parameter_hash,
        "code_version": envelope.code_version,
        "model_hash": envelope.model_hash,
        "random_seed": ABSENT,
        "source_hashes": envelope.source_hashes,
        "k": recorded_k,
        "correspondence": [
            {
                "project_fragment_id": project_id,
                "fixture_fragment_id": fixture_id,
            }
            for project_id, fixture_id in mapped
        ],
        "reference": _REFERENCE,
        "metric": "false_join_rate_at_k",
        "unit": (
            "fraction of the physical-channel top K join hypotheses that are "
            "not a frozen synthetic join"
        ),
        "label_file_hash": hash_value(label_bytes),
        "denominator": denominator,
        "denominator_note": (
            f"top {recorded_k} requested; {denominator} candidate(s) exist"
            if denominator < recorded_k
            else f"top {recorded_k} of {len(ranked)} candidate(s)"
        ),
        "tie_handling": _TIE_RULE,
        "join_list": join_list,
        "false_join_count": false_count,
        "false_join_rate": ((false_count / denominator) if denominator else ABSENT),
        "false_join_rate_undefined_reason": (
            ABSENT if denominator else "no candidate exists in the top K prefix"
        ),
        "is_recall_complement": False,
        "does_not_measure": _DOES_NOT_MEASURE,
        "limiting_questions": ["Q-SCI-15"],
        "previous_report": ABSENT if previous is None else previous.name,
        "previous_report_statement": (
            _NO_PREVIOUS
            if previous is None
            else f"The previous false-join-rate report is {previous.name}."
        ),
    }
    if previous is not None:
        body["previous_join_list"] = _previous_join_list(previous)
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / _report_name(_next_index(report_dir))
    if path.name == "labels.json":
        raise ValueError("Overwriting labels.json is refused.")
    try:
        write_new_file(path, canonical_json_bytes(body))
    except ValueError as exc:
        raise ValueError("A false-join-rate report is a new file.") from exc
    return path


def _require_k(k: int) -> int:
    if isinstance(k, bool) or not isinstance(k, int):
        raise TypeError("K is an integer greater than or equal to 1.")
    if k < 1:
        raise ValueError("K is an integer greater than or equal to 1.")
    return k


def _require_join_envelope(envelope: ProvenanceEnvelope) -> None:
    if not isinstance(envelope, ProvenanceEnvelope):
        raise TypeError("The report copies the cited join envelope.")
    copied = (
        envelope.algorithm_name == _ALGORITHM_NAME
        and envelope.algorithm_version in _ALGORITHM_VERSIONS
        and envelope.model_hash == ABSENT
        and envelope.random_seed is None
    )
    if not copied:
        raise ValueError("The report copies the pairwise_rigid_join envelope.")


def _ranked_joins(
    joins: Sequence[JoinHypothesis],
    envelope: ProvenanceEnvelope,
) -> tuple[JoinHypothesis, ...]:
    if isinstance(joins, str | bytes) or not isinstance(joins, Sequence):
        raise TypeError("Ranked joins are JoinHypothesis rows.")
    stored: list[JoinHypothesis] = []
    for join in joins:
        if not isinstance(join, JoinHypothesis):
            raise TypeError("Ranked joins are JoinHypothesis rows.")
        if join.provenance_id != envelope.id:
            raise ValueError("The report copies the cited join envelope.")
        stored.append(join)
    return tuple(stored)


def _correspondence(
    correspondence: Mapping[uuid.UUID, uuid.UUID],
) -> tuple[tuple[str, str], ...]:
    if not isinstance(correspondence, Mapping):
        raise TypeError(
            "The correspondence maps project fragment ids to fixture fragment ids."
        )
    pairs: list[tuple[str, str]] = []
    for project_id, fixture_id in correspondence.items():
        if not isinstance(project_id, uuid.UUID) or not isinstance(
            fixture_id, uuid.UUID
        ):
            raise TypeError(
                "The correspondence maps project fragment ids to fixture fragment ids."
            )
        pairs.append((str(project_id), str(fixture_id)))
    pairs.sort(key=lambda item: item[0])
    return tuple(pairs)


def _destination(path: Path) -> Path:
    if not isinstance(path, Path):
        raise TypeError(
            "A false-join-rate report is written under a benchmarks directory."
        )
    if path.name == "labels.json":
        raise ValueError("Overwriting labels.json is refused.")
    destination = require_fixture_destination(path)
    if destination.is_file():
        raise ValueError(
            "A false-join-rate report is written under a benchmarks directory."
        )
    return destination


def _label_bytes(path: Path) -> bytes:
    if not path.is_file():
        raise ValueError("A label file with no join row is refused.")
    return path.read_bytes()


def _frozen_pairs(label_bytes: bytes) -> set[frozenset[str]]:
    try:
        loaded = json.loads(label_bytes)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("A label file with no join row is refused.") from exc
    if not isinstance(loaded, list):
        raise ValueError("A label file with no join row is refused.")
    pairs: set[frozenset[str]] = set()
    for item in loaded:
        record = _record(item)
        if record.get("kind") != "join":
            continue
        raw_ids = record.get("fragment_ids")
        if isinstance(raw_ids, str | bytes) or not isinstance(raw_ids, list):
            raise ValueError("A join label cites two fragment ids.")
        if len(raw_ids) != 2:
            raise ValueError("A join label cites two fragment ids.")
        left = _uuid_text(raw_ids[0])
        right = _uuid_text(raw_ids[1])
        if left == right:
            raise ValueError("A join label cites two fragment ids.")
        pairs.add(frozenset((left, right)))
    if not pairs:
        raise ValueError("A label file with no join row is refused.")
    return pairs


def _record(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("A label file lists BenchmarkLabel rows.")
    stored: dict[str, Any] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise ValueError("A label file lists BenchmarkLabel rows.")
        stored[key] = item
    return stored


def _uuid_text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("A join label cites two fragment ids.")
    try:
        parsed = uuid.UUID(value)
    except ValueError as exc:
        raise ValueError("A join label cites two fragment ids.") from exc
    return str(parsed)


def _join_list(
    top: Sequence[JoinHypothesis],
    frozen_pairs: set[frozenset[str]],
    correspondence: Mapping[str, str],
) -> list[dict[str, Any]]:
    listed: list[dict[str, Any]] = []
    for rank, join in enumerate(top, start=1):
        left = correspondence.get(str(join.fragment_a_id))
        right = correspondence.get(str(join.fragment_b_id))
        entry: dict[str, Any] = {
            "rank": rank,
            "join_id": str(join.id),
            "project_fragment_ids": [
                str(join.fragment_a_id),
                str(join.fragment_b_id),
            ],
        }
        if left is None or right is None or left == right:
            entry["status"] = _NO_CORRESPONDENCE
        elif frozenset((left, right)) in frozen_pairs:
            entry["status"] = _FROZEN
            entry["fixture_fragment_ids"] = sorted((left, right))
        else:
            entry["status"] = _NOT_FROZEN
            entry["fixture_fragment_ids"] = sorted((left, right))
        listed.append(entry)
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


def _previous_join_list(path: Path) -> list[dict[str, Any]]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("A false-join-rate report lists every scored join.")
    values = loaded.get("join_list")
    if not isinstance(values, list):
        raise ValueError("A false-join-rate report lists every scored join.")
    copied: list[dict[str, Any]] = []
    for value in values:
        record = _record(value)
        join_id = record.get("join_id")
        status = record.get("status")
        rank = record.get("rank")
        if (
            not isinstance(join_id, str)
            or status not in {_FROZEN, _NOT_FROZEN, _NO_CORRESPONDENCE}
            or isinstance(rank, bool)
            or not isinstance(rank, int)
        ):
            raise ValueError("A false-join-rate report lists every scored join.")
        entry: dict[str, Any] = {
            "rank": rank,
            "join_id": join_id,
            "status": status,
        }
        copied.append(entry)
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
