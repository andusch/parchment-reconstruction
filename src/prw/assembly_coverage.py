"""Assembly coverage at a predeclared N against the frozen synthetic page.

See the assembly-coverage section of ``docs/EVALUATION.md``
(``#assembly-coverage``). For each assembly in the predeclared top N, the
metric reports the fraction of fixture fragments that the assembly places,
the count of unplaced fragments, and the count of recorded gap hypotheses.
The denominator is the fixture fragment count from the frozen ``kind:
page`` row. The report lists every assembly in the top N, not only rank 1.

N is the caller's integer. It is recorded before any label is treated as a
comparison target. This module has no function that chooses N from the
scored assemblies. The first N assemblies are the prefix of the caller
order from ``physical_assembly_order``. Assemblies past N are named as
unscored.

An unplaced fragment stays recorded. A gap hypothesis stays recorded. The
metric does not force a complete page and does not infer a missing
fragment. Gap counts are caller-supplied because ``GapRegion`` rows cite an
assembly id and live outside ``AssemblyContent``. When the caller supplies
no gap counts, every assembly records zero gaps.

A caller-supplied correspondence maps a project fragment id to a fixture
fragment id. That correspondence is recorded in the report and is not
written into ``labels.json``. A placed or unplaced fragment whose project
id is absent from the correspondence is listed with its project id and no
fixture id.

The report copies algorithm name ``rigid_assembly_search``, version ``2``
or ``3``, the parameter hash, ``code_version``, ``model_hash`` ``absent``,
the source hashes, and the absence of ``random_seed`` from the cited
assembly envelope. It does not invent a second envelope. The freeze
identifier is the ``sha256:`` digest of the label-file bytes. Join rows
and placement rows are not scored. The writer does not open TIFF bytes and
does not modify ``labels.json`` or ``provenance.json``. The metric does not
measure real-manuscript coverage. Placement error stays a separate metric.
``Q-SCI-15`` stays open.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from prw.identity import ABSENT, canonical_json_bytes, hash_value, write_new_file
from prw.provenance import AssemblyContent, ProvenanceEnvelope
from prw.synthetic_tear import require_fixture_destination

_ALGORITHM_NAME = "rigid_assembly_search"
_ALGORITHM_VERSIONS = frozenset({"2", "3"})
_NO_PREVIOUS = "No previous assembly-coverage report exists."
_REPORT_DIRECTORY = "assembly_coverage"
_REPORT_PREFIX = "assembly-coverage-"
_DOES_NOT_MEASURE = "real-manuscript coverage"
_REFERENCE = "frozen kind: page row"
_UNSCORED = "unscored"


def write_assembly_coverage(
    benchmarks_dir: Path,
    *,
    envelope: ProvenanceEnvelope,
    ranked_assemblies: Sequence[AssemblyContent],
    n: int,
    correspondence: Mapping[uuid.UUID, uuid.UUID],
    gap_counts: Mapping[uuid.UUID, int] | None = None,
) -> Path:
    """Write one assembly-coverage report under ``benchmarks_dir``.

    ``n`` is the caller's integer, greater than or equal to 1. It is
    recorded before any label is treated as a comparison target.
    ``ranked_assemblies`` is the physical order from assembly rank. The
    first N rows are scored in that order. Assemblies past N are named as
    unscored. ``correspondence`` maps project fragment ids to fixture
    fragment ids. ``gap_counts`` maps an assembly id to its recorded gap
    hypothesis count. When omitted, every assembly records zero gaps.

    See the assembly-coverage section of ``docs/EVALUATION.md``. The
    reference is a frozen ``kind: page`` row. The metric does not measure
    real-manuscript coverage. The first report states that no previous
    assembly-coverage report exists. A later report names the previous
    file, copies that file's assembly list, and leaves that file unchanged.
    """
    recorded_n = _require_n(n)
    _require_assembly_envelope(envelope)
    ranked = _ranked_assemblies(ranked_assemblies, envelope)
    mapped = _correspondence(correspondence)
    gaps = _gap_counts(gap_counts)
    destination = _destination(benchmarks_dir)
    label_path = destination / "labels.json"
    label_bytes = _label_bytes(label_path)
    fixture_fragment_ids = _page_fragment_ids(label_bytes)
    fixture_count = len(fixture_fragment_ids)
    assembly_list = _assembly_list(
        ranked[:recorded_n],
        dict(mapped),
        gaps,
        fixture_count,
    )
    unscored = _unscored(ranked[recorded_n:])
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
        "n": recorded_n,
        "correspondence": [
            {
                "project_fragment_id": project_id,
                "fixture_fragment_id": fixture_id,
            }
            for project_id, fixture_id in mapped
        ],
        "reference": _REFERENCE,
        "metric": "assembly_coverage",
        "unit": (
            "fraction of fixture fragments placed by each assembly in the "
            "predeclared top N, with unplaced and gap counts"
        ),
        "label_file_hash": hash_value(label_bytes),
        "fixture_fragment_count": fixture_count,
        "assembly_list": assembly_list,
        "unscored_assemblies": unscored,
        "does_not_measure": _DOES_NOT_MEASURE,
        "limiting_questions": ["Q-SCI-15"],
        "previous_report": ABSENT if previous is None else previous.name,
        "previous_report_statement": (
            _NO_PREVIOUS
            if previous is None
            else f"The previous assembly-coverage report is {previous.name}."
        ),
    }
    if previous is not None:
        body["previous_assembly_list"] = _previous_assembly_list(previous)
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / _report_name(_next_index(report_dir))
    if path.name == "labels.json":
        raise ValueError("Overwriting labels.json is refused.")
    try:
        write_new_file(path, canonical_json_bytes(body))
    except ValueError as exc:
        raise ValueError("An assembly-coverage report is a new file.") from exc
    return path


def _require_n(n: int) -> int:
    if isinstance(n, bool) or not isinstance(n, int):
        raise TypeError("N is an integer greater than or equal to 1.")
    if n < 1:
        raise ValueError("N is an integer greater than or equal to 1.")
    return n


def _require_assembly_envelope(envelope: ProvenanceEnvelope) -> None:
    if not isinstance(envelope, ProvenanceEnvelope):
        raise TypeError("The report copies the cited assembly envelope.")
    copied = (
        envelope.algorithm_name == _ALGORITHM_NAME
        and envelope.algorithm_version in _ALGORITHM_VERSIONS
        and envelope.model_hash == ABSENT
        and envelope.random_seed is None
    )
    if not copied:
        raise ValueError("The report copies the rigid_assembly_search envelope.")


def _ranked_assemblies(
    assemblies: Sequence[AssemblyContent],
    envelope: ProvenanceEnvelope,
) -> tuple[AssemblyContent, ...]:
    if isinstance(assemblies, str | bytes) or not isinstance(assemblies, Sequence):
        raise TypeError("Ranked assemblies are AssemblyContent rows.")
    stored: list[AssemblyContent] = []
    for assembly in assemblies:
        if not isinstance(assembly, AssemblyContent):
            raise TypeError("Ranked assemblies are AssemblyContent rows.")
        if assembly.provenance_id != envelope.id:
            raise ValueError("The report copies the cited assembly envelope.")
        stored.append(assembly)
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


def _gap_counts(gap_counts: Mapping[uuid.UUID, int] | None) -> dict[str, int]:
    if gap_counts is None:
        return {}
    if not isinstance(gap_counts, Mapping):
        raise TypeError("Gap counts map an assembly id to a non-negative integer.")
    stored: dict[str, int] = {}
    for assembly_id, count in gap_counts.items():
        if not isinstance(assembly_id, uuid.UUID):
            raise TypeError("Gap counts map an assembly id to a non-negative integer.")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("Gap counts map an assembly id to a non-negative integer.")
        stored[str(assembly_id)] = count
    return stored


def _destination(path: Path) -> Path:
    if not isinstance(path, Path):
        raise TypeError(
            "An assembly-coverage report is written under a benchmarks directory."
        )
    if path.name == "labels.json":
        raise ValueError("Overwriting labels.json is refused.")
    destination = require_fixture_destination(path)
    if destination.is_file():
        raise ValueError(
            "An assembly-coverage report is written under a benchmarks directory."
        )
    return destination


def _label_bytes(path: Path) -> bytes:
    if not path.is_file():
        raise ValueError("A label file with no page row is refused.")
    return path.read_bytes()


def _page_fragment_ids(label_bytes: bytes) -> tuple[str, ...]:
    try:
        loaded = json.loads(label_bytes)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("A label file with no page row is refused.") from exc
    if not isinstance(loaded, list):
        raise ValueError("A label file with no page row is refused.")
    for item in loaded:
        record = _record(item)
        if record.get("kind") != "page":
            continue
        raw_ids = record.get("fragment_ids")
        if isinstance(raw_ids, str | bytes) or not isinstance(raw_ids, list):
            raise ValueError("A page label lists its fragment ids.")
        if not raw_ids:
            raise ValueError("A page label lists its fragment ids.")
        return tuple(_uuid_text(value) for value in raw_ids)
    raise ValueError("A label file with no page row is refused.")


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
        raise ValueError("A page label lists its fragment ids.")
    try:
        parsed = uuid.UUID(value)
    except ValueError as exc:
        raise ValueError("A page label lists its fragment ids.") from exc
    return str(parsed)


def _assembly_list(
    ranked: Sequence[AssemblyContent],
    correspondence: Mapping[str, str],
    gap_counts: Mapping[str, int],
    fixture_count: int,
) -> list[dict[str, Any]]:
    listed: list[dict[str, Any]] = []
    for rank, assembly in enumerate(ranked, start=1):
        placed_project = [item.fragment_id for item in assembly.placements]
        placed_fixture = sorted(
            fixture_id
            for fragment_id in placed_project
            if (fixture_id := correspondence.get(str(fragment_id))) is not None
        )
        unplaced_project = [
            fragment_id
            for fragment_id in assembly.unplaced_fragment_ids
            if fragment_id not in set(placed_project)
        ]
        unplaced_fixture = sorted(
            fixture_id
            for fragment_id in unplaced_project
            if (fixture_id := correspondence.get(str(fragment_id))) is not None
        )
        gap_count = gap_counts.get(str(assembly.id), 0)
        entry: dict[str, Any] = {
            "rank": rank,
            "assembly_id": str(assembly.id),
            "placed_count": len(placed_project),
            "placed_fixture_fragment_ids": placed_fixture,
            "unplaced_count": len(unplaced_project),
            "unplaced_fixture_fragment_ids": unplaced_fixture,
            "gap_count": gap_count,
            "coverage": (len(placed_project) / fixture_count)
            if fixture_count
            else ABSENT,
        }
        listed.append(entry)
    return listed


def _unscored(ranked: Sequence[AssemblyContent]) -> list[dict[str, str]]:
    return [
        {"assembly_id": str(assembly.id), "status": _UNSCORED} for assembly in ranked
    ]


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


def _previous_assembly_list(path: Path) -> list[dict[str, Any]]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("An assembly-coverage report lists every scored assembly.")
    values = loaded.get("assembly_list")
    if not isinstance(values, list):
        raise ValueError("An assembly-coverage report lists every scored assembly.")
    copied: list[dict[str, Any]] = []
    for value in values:
        record = _record(value)
        assembly_id = record.get("assembly_id")
        rank = record.get("rank")
        if (
            not isinstance(assembly_id, str)
            or isinstance(rank, bool)
            or not isinstance(rank, int)
        ):
            raise ValueError("An assembly-coverage report lists every scored assembly.")
        copied.append({"rank": rank, "assembly_id": assembly_id})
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
