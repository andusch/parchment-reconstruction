"""Headless export of one project bundle, and verify of a written bundle.

The use case writes a directory bundle. It does not write a zip.
Metadata-only records ``SourceImage`` rows, including each ``content_hash``,
writes no ``sources/``, and stays labeled non-auditable. An audit bundle
copies master bytes from ``originals/`` into ``sources/``, named by the
lowercase SHA-256 hex digest, and records those hashes. A missing cited
original or a checksum mismatch fails the audit export. It does not fall
back to metadata-only. Actor strings are omitted unless the caller opts in.
The restriction note is displayed and does not block export. Verify
recomputes every hash recorded in ``bundle_manifest.json``. The manifest
does not hash itself. A mismatch names the file. Every join is a
hypothesis. Rank 1 is not a mate. The bundle is not a claim that a join or
a reading is historically correct.

These helpers are internal. They are not a stable public API. Command names
and flags are unfrozen.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import prw
from prw.identity import canonical_json_bytes, hash_value, write_new_file
from prw.reconstructions import working_reconstruction_label
from prw.schema import ORIGINALS_DIR, SCHEMA_VERSION, StoreError
from prw.store import NO_RESTRICTION_NOTE, ProjectStore, open_project
from prw.syncroot import Platform

STANDING_BANNER = "Every join is a hypothesis. Rank 1 is not a mate."

ExportType = Literal["metadata-only", "audit"]
CoverageMode = Literal["all", "top-n"]
HypothesisType = Literal["join", "assembly", "reading"]
ScoreChannel = Literal["physical", "htr", "language"]

NON_AUDITABLE = "non-auditable"
AUDIT_LABEL = "audit"
Q_SCI_15 = "The bundle is not a claim that a join or a reading is historically correct."
ACTOR_OMITTED = "omitted"
ACTOR_INCLUDED = "included"
EDITORIAL_CONVENTION = "leiden"
SOURCES_DIR = "sources"
NONEMPTY_DESTINATION = "The export destination is not empty."
MISSING_PARENT = "The export destination's parent directory does not exist."
MISSING_ORIGINAL = "A cited original is missing."
CHECKSUM_FAILED = "A cited original failed its checksum."
MANIFEST_NAME = "bundle_manifest.json"
MISSING_BUNDLE = "The export bundle is not a directory."
MISSING_MANIFEST = "The export bundle has no bundle_manifest.json."
INVALID_MANIFEST = "bundle_manifest.json is not a readable export manifest."
MANIFEST_LISTS_ITSELF = "bundle_manifest.json does not hash itself."
_HEX_DIGEST = frozenset("0123456789abcdef")
TOP_N_REQUIRED = (
    "A top-N cut requires --coverage top-n, --hypothesis-type, --channel, and --top-n."
)
COVERAGE_ALL_EXTRA = (
    "Coverage all does not take --hypothesis-type, --channel, or --top-n."
)

_ACTOR_FIELDS = frozenset({"actor", "operator_id", "session_id", "recorded_by"})
_CLASS_HYPOTHESIS_TABLES = frozenset({"join_hypothesis", "assembly_hypothesis"})
_OMITTED_RUN = frozenset({"failed", "cancelled"})
_TYPE_TABLE: dict[HypothesisType, str] = {
    "join": "join_hypothesis",
    "assembly": "assembly_hypothesis",
    "reading": "reading_hypothesis",
}

RECORD_FILES: tuple[tuple[str, str], ...] = (
    ("source_image", "records/source_image.jsonl"),
    ("coordinate_frame", "records/coordinate_frame.jsonl"),
    ("page_frame", "records/page_frame.jsonl"),
    ("calibration_observation", "records/calibration_observation.jsonl"),
    ("calibration_transform", "records/calibration_transform.jsonl"),
    ("fragment", "records/fragment.jsonl"),
    ("fragment_outline_revision", "records/fragment_outline_revision.jsonl"),
    ("edge_arc", "records/edge_arc.jsonl"),
    ("rigid_transform", "records/rigid_transform.jsonl"),
    ("join_hypothesis", "records/join_hypothesis.jsonl"),
    ("assembly_hypothesis", "records/assembly_hypothesis.jsonl"),
    ("reading_hypothesis", "records/reading_hypothesis.jsonl"),
    ("grapheme_hypothesis", "records/grapheme_hypothesis.jsonl"),
    ("text_line_hypothesis", "records/text_line_hypothesis.jsonl"),
    ("text_line_order", "records/text_line_order.jsonl"),
    ("screening_event", "records/screening_event.jsonl"),
    ("working_reconstruction", "records/working_reconstruction.jsonl"),
    ("gap_region", "records/gap_region.jsonl"),
    ("scholarly_restoration", "records/scholarly_restoration.jsonl"),
    ("status_event", "records/status_event.jsonl"),
    ("validation_decision", "records/validation_decision.jsonl"),
    ("protocol_exception", "records/protocol_exception.jsonl"),
    ("integrity_failure", "records/integrity_failure.jsonl"),
)
RUN_FILES: tuple[tuple[str, str], ...] = (
    ("provenance_envelope", "runs/envelopes.jsonl"),
    ("algorithm_run", "runs/algorithm_run.jsonl"),
)
BUNDLE_PATHS: tuple[str, ...] = (
    MANIFEST_NAME,
    "README",
    *(path for _table, path in RECORD_FILES),
    *(path for _table, path in RUN_FILES),
)


class ExportError(ValueError):
    """The export request was refused."""


class ExportVerifyError(ValueError):
    """The written bundle could not be read for verification."""


@dataclass(frozen=True, slots=True)
class ExportRequest:
    """One metadata-only or audit export."""

    project: Path
    out: Path
    export_type: ExportType = "metadata-only"
    coverage: CoverageMode = "all"
    hypothesis_type: HypothesisType | None = None
    channel: ScoreChannel | None = None
    top_n: int | None = None
    include_actor_strings: bool = False
    dry_run: bool = False


@dataclass(frozen=True, slots=True)
class BundleFile:
    """One file the bundle lists. ``sha256`` includes the algorithm identifier."""

    path: str
    byte_count: int
    sha256: str


@dataclass(frozen=True, slots=True)
class ExportPlan:
    """The files, hashes, and statements one export would write."""

    export_type: ExportType
    label: str
    coverage: dict[str, object]
    actor_strings: str
    restriction_note: str
    restriction_note_stored: bool
    files: tuple[BundleFile, ...]
    payloads: dict[str, bytes]
    row_counts: dict[str, int]
    working_reconstructions: tuple[str, ...]
    project_id: str
    schema_version: int
    code_version: str


@dataclass(frozen=True, slots=True)
class ExportResult:
    """The printed plan, and whether the bundle was written."""

    plan: ExportPlan
    written: bool
    out: Path
    notices: tuple[object, ...]
    dry_run: bool


@dataclass(frozen=True, slots=True)
class VerifiedFile:
    """One listed file after its bytes were hashed."""

    path: str
    byte_count: int
    sha256: str
    recorded_byte_count: int
    recorded_sha256: str
    match: bool


@dataclass(frozen=True, slots=True)
class ExportVerifyResult:
    """The recomputed hashes of one written bundle."""

    bundle: Path
    ok: bool
    export_type: str
    label: str
    coverage: dict[str, object]
    actor_strings: str
    restriction_note: str
    files: tuple[VerifiedFile, ...]
    problems: tuple[str, ...]


def export_bundle(
    request: ExportRequest,
    *,
    home: Path,
    env: Mapping[str, str],
    platform: Platform,
) -> ExportResult:
    """Plan a bundle, print-ready, and write it unless dry-run.

    Dry run writes nothing, including the destination directory. A write
    creates ``DIR`` when the parent exists and refuses a non-empty
    destination. The sync-root warning on ``DIR`` does not refuse. An audit
    plan copies verified master bytes. A missing cited original or a
    checksum mismatch raises and writes nothing.
    """
    _validate_request(request)
    destination = request.out
    store = open_project(
        request.project,
        home=home,
        env=env,
        platform=platform,
        export_dir=destination,
    )
    try:
        plan = plan_export(store, request)
        _check_destination(destination, create=False)
        if request.dry_run:
            return ExportResult(plan, False, destination, store.notices, dry_run=True)
        _write_bundle(destination, plan)
        return ExportResult(plan, True, destination, store.notices, dry_run=False)
    finally:
        store.close()


def plan_export(store: ProjectStore, request: ExportRequest) -> ExportPlan:
    """Return the bundle bytes and hashes without writing."""
    _validate_request(request)
    include_actors = request.include_actor_strings
    tables = _load_tables(store)
    kept = _coverage_ids(tables, request)
    reconstruction_lines: list[str] = []
    payloads: dict[str, bytes] = {}
    row_counts: dict[str, int] = {}
    for table, relative in (*RECORD_FILES, *RUN_FILES):
        rows = tables[table]
        if table in _TYPE_TABLE.values() and kept is not None:
            type_name = _type_for_table(table)
            if type_name == request.hypothesis_type:
                rows = tuple(row for row in rows if str(row["id"]) in kept)
        exported = tuple(
            _export_row(table, row, tables, include_actors=include_actors)
            for row in rows
        )
        if table == "working_reconstruction":
            reconstruction_lines = [_reconstruction_listing(row) for row in exported]
        payloads[relative] = _jsonl_bytes(exported)
        row_counts[table] = len(exported)
    if request.export_type == "audit":
        payloads.update(_audit_source_payloads(store, tables))
    note_row = store.current_restriction_note()
    if note_row is None:
        restriction_note = NO_RESTRICTION_NOTE
        stored = False
    else:
        note = note_row["note"]
        if not isinstance(note, str):
            raise StoreError("restriction_note.note is text.")
        restriction_note = note
        stored = True
    actor_strings = ACTOR_INCLUDED if include_actors else ACTOR_OMITTED
    coverage = _coverage_payload(request)
    label = NON_AUDITABLE if request.export_type == "metadata-only" else AUDIT_LABEL
    readme = _readme_bytes(
        export_type=request.export_type,
        restriction_note=restriction_note,
        coverage=coverage,
        actor_strings=actor_strings,
        reconstructions=tuple(reconstruction_lines),
        row_counts=row_counts,
    )
    payloads["README"] = readme
    listed = _file_list(payloads)
    manifest = _manifest_bytes(
        store=store,
        export_type=request.export_type,
        label=label,
        coverage=coverage,
        actor_strings=actor_strings,
        restriction_note=restriction_note,
        restriction_note_stored=stored,
        files=listed,
        row_counts=row_counts,
    )
    payloads[MANIFEST_NAME] = manifest
    files = (
        BundleFile(
            MANIFEST_NAME,
            len(manifest),
            hash_value(manifest),
        ),
        *listed,
    )
    return ExportPlan(
        export_type=request.export_type,
        label=label,
        coverage=coverage,
        actor_strings=actor_strings,
        restriction_note=restriction_note,
        restriction_note_stored=stored,
        files=files,
        payloads=payloads,
        row_counts=row_counts,
        working_reconstructions=tuple(reconstruction_lines),
        project_id=store.project_id,
        schema_version=SCHEMA_VERSION,
        code_version=prw.__version__,
    )


def export_payload(result: ExportResult) -> dict[str, Any]:
    """Return the CLI JSON object for one planned or written bundle."""
    plan = result.plan
    return {
        "record": "Export",
        "dry_run": result.dry_run,
        "written": result.written,
        "out": str(result.out),
        "export_type": plan.export_type,
        "label": plan.label,
        "coverage": plan.coverage,
        "actor_strings": plan.actor_strings,
        "restriction_note": plan.restriction_note,
        "restriction_note_stored": plan.restriction_note_stored,
        "editorial_convention": EDITORIAL_CONVENTION,
        "banner": STANDING_BANNER,
        "q_sci_15": Q_SCI_15,
        "schema_version": plan.schema_version,
        "code_version": plan.code_version,
        "project_id": plan.project_id,
        "row_counts": plan.row_counts,
        "working_reconstructions": list(plan.working_reconstructions),
        "files": [
            {
                "path": item.path,
                "byte_count": item.byte_count,
                "sha256": item.sha256,
            }
            for item in plan.files
        ],
    }


def _validate_request(request: ExportRequest) -> None:
    if request.export_type not in {"metadata-only", "audit"}:
        raise ExportError("Export type is metadata-only or audit.")
    extras = (
        request.hypothesis_type is not None
        or request.channel is not None
        or request.top_n is not None
    )
    if request.coverage == "all":
        if extras:
            raise ExportError(COVERAGE_ALL_EXTRA)
        return
    if request.coverage != "top-n":
        raise ExportError("Coverage is all or top-n.")
    if (
        request.hypothesis_type is None
        or request.channel is None
        or request.top_n is None
    ):
        raise ExportError(TOP_N_REQUIRED)
    if isinstance(request.top_n, bool) or request.top_n < 1:
        raise ExportError("top-n is a positive integer.")


def _load_tables(store: ProjectStore) -> dict[str, tuple[dict[str, object], ...]]:
    names = [table for table, _path in (*RECORD_FILES, *RUN_FILES)]
    return {name: store.list_rows(name) for name in names}


def _coverage_ids(
    tables: Mapping[str, tuple[dict[str, object], ...]],
    request: ExportRequest,
) -> frozenset[str] | None:
    if request.coverage == "all":
        return None
    hypothesis_type = request.hypothesis_type
    channel = request.channel
    top_n = request.top_n
    if hypothesis_type is None or channel is None or top_n is None:
        raise ExportError(TOP_N_REQUIRED)
    table = _TYPE_TABLE[hypothesis_type]
    ranked = _rank_named(
        tables[table],
        tables["status_event"],
        tables["algorithm_run"],
        hypothesis_type=hypothesis_type,
        channel=channel,
    )
    kept: set[str] = set()
    by_run: dict[str, list[tuple[float, str]]] = {}
    for score, row_id, run_key in ranked:
        by_run.setdefault(run_key, []).append((score, row_id))
    for items in by_run.values():
        items.sort(key=lambda item: (-item[0], uuid.UUID(item[1]).bytes))
        for _score, row_id in items[:top_n]:
            kept.add(row_id)
    return frozenset(kept)


def _rank_named(
    rows: Sequence[Mapping[str, object]],
    events: Sequence[Mapping[str, object]],
    runs: Sequence[Mapping[str, object]],
    *,
    hypothesis_type: HypothesisType,
    channel: ScoreChannel,
) -> tuple[tuple[float, str, str], ...]:
    latest = _latest_status(events)
    run_status = {
        str(row["id"]): str(row["status"])
        for row in runs
        if "id" in row and "status" in row
    }
    ranked: list[tuple[float, str, str]] = []
    for row in rows:
        row_id = str(row["id"])
        status = latest.get(row_id)
        if status is None:
            raise ExportError(f"A {hypothesis_type} has a status event.")
        if status == "invalidated":
            continue
        score = _channel_score(row, channel, hypothesis_type)
        if score is None:
            continue
        value, run_id = score
        status_word = run_status.get(run_id)
        if status_word is None:
            cited = row.get("run_id")
            if cited is None:
                ranked.append((value, row_id, run_id))
                continue
            raise ExportError(f"A {hypothesis_type} cites its run.")
        if status_word in _OMITTED_RUN:
            continue
        if status_word != "completed":
            raise ExportError(
                f"A {hypothesis_type} run is completed, failed, or cancelled."
            )
        ranked.append((value, row_id, run_id))
    return tuple(ranked)


def _channel_score(
    row: Mapping[str, object],
    channel: ScoreChannel,
    hypothesis_type: HypothesisType,
) -> tuple[float, str] | None:
    scores = row.get("scores")
    if scores is None:
        return None
    if isinstance(scores, str | bytes) or not isinstance(scores, Sequence):
        raise ExportError("scores is a JSON array.")
    found: list[tuple[float, str]] = []
    for item in scores:
        if not isinstance(item, Mapping):
            raise ExportError("A score is a JSON object.")
        if item.get("channel") != channel:
            continue
        if item.get("hypothesis_type") != hypothesis_type:
            continue
        value = item.get("value")
        run_id = item.get("run_id")
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ExportError("A score value is a number.")
        if not isinstance(run_id, str):
            raise ExportError("A score run_id is a UUID.")
        found.append((float(value), run_id))
    if not found:
        return None
    if len(found) != 1:
        raise ExportError("A hypothesis has one score on that channel.")
    return found[0]


def _latest_status(
    events: Sequence[Mapping[str, object]],
) -> dict[str, str]:
    latest: dict[str, str] = {}
    for event in events:
        target = event.get("target_id")
        status = event.get("status")
        if not isinstance(target, str) or not isinstance(status, str):
            raise ExportError("A status event has a target and a status.")
        latest[target] = status
    return latest


def _export_row(
    table: str,
    row: Mapping[str, object],
    tables: Mapping[str, tuple[dict[str, object], ...]],
    *,
    include_actors: bool,
) -> dict[str, object]:
    exported = dict(row)
    if table in _CLASS_HYPOTHESIS_TABLES and "epistemic_class" not in exported:
        exported["epistemic_class"] = "hypothesis"
    if table == "working_reconstruction":
        exported["label"] = working_reconstruction_label(str(exported["name"]))
        exported["assembly_status"] = _assembly_status(
            str(exported["assembly_id"]), tables["status_event"]
        )
    if table == "gap_region":
        exported.pop("gap_kind", None)
        exported.pop("label", None)
    if not include_actors:
        for field in _ACTOR_FIELDS:
            exported.pop(field, None)
    return exported


def _assembly_status(assembly_id: str, events: Sequence[Mapping[str, object]]) -> str:
    latest = _latest_status(events)
    status = latest.get(assembly_id)
    if status is None:
        return "absent"
    return status


def _reconstruction_listing(row: Mapping[str, object]) -> str:
    label = row.get("label")
    status = row.get("assembly_status")
    if not isinstance(label, str) or not isinstance(status, str):
        raise ExportError("A working reconstruction listing has a label and a status.")
    return f"{label} (assembly status: {status})"


def _jsonl_bytes(rows: Sequence[Mapping[str, object]]) -> bytes:
    if not rows:
        return b""
    lines = [canonical_json_bytes(_json_ready_row(row)) for row in rows]
    return b"\n".join(lines) + b"\n"


def _json_ready_row(row: Mapping[str, object]) -> dict[str, object]:
    ready: dict[str, object] = {}
    for key, value in row.items():
        ready[key] = _json_ready_value(value)
    return ready


def _json_ready_value(value: object) -> object:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_ready_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_ready_value(item) for item in value]
    return value


def _readme_bytes(
    *,
    export_type: ExportType,
    restriction_note: str,
    coverage: Mapping[str, object],
    actor_strings: str,
    reconstructions: tuple[str, ...],
    row_counts: Mapping[str, int],
) -> bytes:
    coverage_line = _coverage_statement(coverage)
    if export_type == "audit":
        type_lines = [
            "This bundle is an audit export.",
            "Master bytes are copied from originals/ into sources/.",
            "Each sources/ file is named by the lowercase SHA-256 hex digest.",
            "A reviewer can recompute those hashes from bytes in this bundle.",
        ]
    else:
        type_lines = [
            "This bundle is metadata-only and labeled non-auditable.",
            "Source hashes are recorded. Master bytes are omitted.",
            "A reviewer cannot recompute those hashes from bytes in this bundle.",
        ]
    lines = [
        STANDING_BANNER,
        "",
        *type_lines,
        "",
        Q_SCI_15,
        "Q-SCI-15 stays open.",
        "",
        f"Restriction note: {restriction_note}",
        f"Coverage: {coverage_line}",
        f"actor_strings: {actor_strings}",
        f"editorial_convention: {EDITORIAL_CONVENTION}",
        "No Leiden marker text is filled while scholarly_restoration is empty."
        if row_counts.get("scholarly_restoration", 0) == 0
        else "Leiden marker text is filled from each stored restoration.",
        "No supplied letters are invented.",
        "",
        f"gap_region rows: {row_counts.get('gap_region', 0)}",
        f"scholarly_restoration rows: {row_counts.get('scholarly_restoration', 0)}",
        "",
    ]
    if reconstructions:
        lines.append("Working reconstructions:")
        lines.extend(reconstructions)
    else:
        lines.append("No working reconstruction is stored.")
    lines.append("")
    return ("\n".join(lines)).encode("utf-8")


def _coverage_payload(request: ExportRequest) -> dict[str, object]:
    if request.coverage == "all":
        return {"mode": "all", "every_hypothesis": True}
    return {
        "mode": "top-n",
        "every_hypothesis": False,
        "hypothesis_type": request.hypothesis_type,
        "channel": request.channel,
        "top_n": request.top_n,
        "other_hypothesis_types": "complete",
        "cross_type_total_order": False,
    }


def _coverage_statement(coverage: Mapping[str, object]) -> str:
    if coverage.get("mode") == "all":
        return "every hypothesis"
    return (
        f"top-{coverage.get('top_n')} {coverage.get('hypothesis_type')} "
        f"hypotheses on the {coverage.get('channel')} channel; "
        "other hypothesis types stay complete"
    )


def _file_list(payloads: Mapping[str, bytes]) -> tuple[BundleFile, ...]:
    listed: list[BundleFile] = []
    for path in BUNDLE_PATHS:
        if path == MANIFEST_NAME:
            continue
        data = payloads[path]
        listed.append(BundleFile(path, len(data), hash_value(data)))
    source_paths = sorted(
        path for path in payloads if path.startswith(f"{SOURCES_DIR}/")
    )
    for path in source_paths:
        data = payloads[path]
        listed.append(BundleFile(path, len(data), hash_value(data)))
    return tuple(listed)


def _manifest_bytes(
    *,
    store: ProjectStore,
    export_type: ExportType,
    label: str,
    coverage: Mapping[str, object],
    actor_strings: str,
    restriction_note: str,
    restriction_note_stored: bool,
    files: Sequence[BundleFile],
    row_counts: Mapping[str, int],
) -> bytes:
    payload = {
        "export_type": export_type,
        "label": label,
        "coverage": dict(coverage),
        "actor_strings": actor_strings,
        "restriction_note": restriction_note,
        "restriction_note_stored": restriction_note_stored,
        "editorial_convention": EDITORIAL_CONVENTION,
        "schema_version": SCHEMA_VERSION,
        "code_version": prw.__version__,
        "project_id": store.project_id,
        "row_counts": dict(row_counts),
        "files": [
            {
                "path": item.path,
                "byte_count": item.byte_count,
                "sha256": item.sha256,
            }
            for item in files
        ],
    }
    return canonical_json_bytes(payload) + b"\n"


def _check_destination(destination: Path, *, create: bool) -> None:
    if destination.is_symlink():
        raise ExportError("The export destination is not a symlink.")
    if destination.exists():
        if not destination.is_dir():
            raise ExportError("The export destination is a directory.")
        if any(destination.iterdir()):
            raise ExportError(NONEMPTY_DESTINATION)
        return
    parent = destination.parent
    if not parent.exists() or not parent.is_dir():
        raise ExportError(MISSING_PARENT)
    if create:
        destination.mkdir()


def _write_bundle(destination: Path, plan: ExportPlan) -> None:
    _check_destination(destination, create=True)
    directories = {
        Path(path).parent for path in BUNDLE_PATHS if Path(path).parent != Path(".")
    }
    source_paths = tuple(
        path for path in plan.payloads if path.startswith(f"{SOURCES_DIR}/")
    )
    if source_paths or plan.export_type == "audit":
        directories.add(Path(SOURCES_DIR))
    for relative in sorted(directories, key=lambda item: item.as_posix()):
        (destination / relative).mkdir(parents=True, exist_ok=True)
    for path in BUNDLE_PATHS:
        target = destination / path
        write_new_file(target, plan.payloads[path])
    for path in sorted(source_paths):
        target = destination / path
        write_new_file(target, plan.payloads[path])


def _audit_source_payloads(
    store: ProjectStore,
    tables: Mapping[str, tuple[dict[str, object], ...]],
) -> dict[str, bytes]:
    originals = store.root / ORIGINALS_DIR
    if originals.is_symlink() or not originals.is_dir():
        raise ExportError("originals/ is not a directory.")
    cited = _cited_digests(tables)
    present: dict[str, bytes] = {}
    for path in sorted(originals.iterdir(), key=lambda item: item.name):
        relative = f"{ORIGINALS_DIR}/{path.name}"
        if path.is_symlink() or not path.is_file():
            raise ExportError(f"{relative} is not a file.")
        if not _is_hex_digest(path.name):
            raise ExportError(f"{relative} is not a content hash.")
        try:
            data = store.read_original(relative)
        except StoreError as exc:
            raise ExportError(f"{CHECKSUM_FAILED} {relative}") from exc
        if hash_value(data) != f"sha256:{path.name}":
            raise ExportError(f"{CHECKSUM_FAILED} {relative}")
        present[path.name] = data
    missing = cited - set(present)
    if missing:
        listed = ", ".join(f"{ORIGINALS_DIR}/{digest}" for digest in sorted(missing))
        raise ExportError(f"{MISSING_ORIGINAL} {listed}")
    for row in tables["source_image"]:
        digest = _hex_digest(row.get("content_hash"))
        stored = present.get(digest)
        if stored is None:
            raise ExportError(f"{MISSING_ORIGINAL} {ORIGINALS_DIR}/{digest}")
        expected = row.get("content_hash")
        if hash_value(stored) != expected:
            raise ExportError(f"{CHECKSUM_FAILED} {ORIGINALS_DIR}/{digest}")
        byte_length = row.get("byte_length")
        if byte_length != len(stored):
            raise ExportError(f"{CHECKSUM_FAILED} {ORIGINALS_DIR}/{digest}")
        storage_path = row.get("storage_path")
        if storage_path != f"{ORIGINALS_DIR}/{digest}":
            raise ExportError("storage_path is originals/ plus the content digest.")
    return {f"{SOURCES_DIR}/{name}": data for name, data in present.items()}


def _cited_digests(
    tables: Mapping[str, tuple[dict[str, object], ...]],
) -> frozenset[str]:
    cited: set[str] = set()
    for row in tables["source_image"]:
        cited.add(_hex_digest(row.get("content_hash")))
    for row in tables["provenance_envelope"]:
        hashes = row.get("source_hashes")
        if isinstance(hashes, str | bytes) or not isinstance(hashes, Sequence):
            raise ExportError("source_hashes is a JSON array of sha256: digests.")
        for item in hashes:
            if item == "absent":
                continue
            cited.add(_hex_digest(item))
    return frozenset(cited)


def _hex_digest(value: object) -> str:
    if not isinstance(value, str) or not value.startswith("sha256:"):
        raise ExportError("A source hash is sha256: plus lowercase hexadecimal.")
    digest = value.removeprefix("sha256:")
    if not _is_hex_digest(digest):
        raise ExportError("A source hash is sha256: plus lowercase hexadecimal.")
    return digest


def _is_hex_digest(value: str) -> bool:
    return len(value) == 64 and all(char in _HEX_DIGEST for char in value)


def _type_for_table(table: str) -> HypothesisType:
    for name, stored in _TYPE_TABLE.items():
        if stored == table:
            return name
    raise ExportError(f"{table} is not a ranked hypothesis table.")


def verify_bundle(bundle: Path) -> ExportVerifyResult:
    """Recompute every hash recorded in ``bundle_manifest.json``.

    The manifest does not hash itself. A missing listed file, a byte-count
    mismatch, a hash mismatch, or an unlisted file is a problem that names
    the file. Metadata-only source hashes stay recorded and are not
    recomputed from bytes, because those bytes are omitted.
    """
    root = _verify_root(bundle)
    manifest = _read_manifest(root)
    listed = _manifest_files(manifest)
    present = _present_files(root)
    problems: list[str] = []
    verified: list[VerifiedFile] = []
    listed_paths = {item.path for item in listed}
    for item in listed:
        verified.append(_verify_listed_file(root, item, problems))
    for path in sorted(present - listed_paths - {MANIFEST_NAME}):
        problems.append(f"Unlisted file: {path}")
    export_type = manifest.get("export_type")
    label = manifest.get("label")
    coverage = manifest.get("coverage")
    actor_strings = manifest.get("actor_strings")
    restriction_note = manifest.get("restriction_note")
    if not isinstance(export_type, str):
        raise ExportVerifyError(INVALID_MANIFEST)
    if not isinstance(label, str):
        raise ExportVerifyError(INVALID_MANIFEST)
    if not isinstance(coverage, dict):
        raise ExportVerifyError(INVALID_MANIFEST)
    if not isinstance(actor_strings, str):
        raise ExportVerifyError(INVALID_MANIFEST)
    if not isinstance(restriction_note, str):
        raise ExportVerifyError(INVALID_MANIFEST)
    return ExportVerifyResult(
        bundle=root,
        ok=not problems,
        export_type=export_type,
        label=label,
        coverage=dict(coverage),
        actor_strings=actor_strings,
        restriction_note=restriction_note,
        files=tuple(verified),
        problems=tuple(problems),
    )


def verify_payload(result: ExportVerifyResult) -> dict[str, Any]:
    """Return the CLI JSON object for one verified bundle."""
    return {
        "record": "ExportVerify",
        "bundle": str(result.bundle),
        "ok": result.ok,
        "export_type": result.export_type,
        "label": result.label,
        "coverage": result.coverage,
        "actor_strings": result.actor_strings,
        "restriction_note": result.restriction_note,
        "banner": STANDING_BANNER,
        "q_sci_15": Q_SCI_15,
        "files": [
            {
                "path": item.path,
                "byte_count": item.byte_count,
                "sha256": item.sha256,
                "recorded_byte_count": item.recorded_byte_count,
                "recorded_sha256": item.recorded_sha256,
                "match": item.match,
            }
            for item in result.files
        ],
        "problems": list(result.problems),
    }


def _verify_root(bundle: Path) -> Path:
    if bundle.is_symlink() or not bundle.is_dir():
        raise ExportVerifyError(MISSING_BUNDLE)
    return bundle


def _read_manifest(root: Path) -> dict[str, object]:
    path = root / MANIFEST_NAME
    if path.is_symlink() or not path.is_file():
        raise ExportVerifyError(MISSING_MANIFEST)
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ExportVerifyError(INVALID_MANIFEST) from exc
    if not isinstance(loaded, dict):
        raise ExportVerifyError(INVALID_MANIFEST)
    return loaded


def _manifest_files(manifest: Mapping[str, object]) -> tuple[BundleFile, ...]:
    raw = manifest.get("files")
    if isinstance(raw, str | bytes) or not isinstance(raw, Sequence):
        raise ExportVerifyError(INVALID_MANIFEST)
    listed: list[BundleFile] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, Mapping):
            raise ExportVerifyError(INVALID_MANIFEST)
        path = item.get("path")
        byte_count = item.get("byte_count")
        sha256 = item.get("sha256")
        if not isinstance(path, str) or path == "":
            raise ExportVerifyError(INVALID_MANIFEST)
        if path == MANIFEST_NAME:
            raise ExportVerifyError(MANIFEST_LISTS_ITSELF)
        if not _safe_relative(path):
            raise ExportVerifyError(f"Listed path is not inside the bundle: {path}")
        if path in seen:
            raise ExportVerifyError(f"Listed path is repeated: {path}")
        if isinstance(byte_count, bool) or not isinstance(byte_count, int):
            raise ExportVerifyError(INVALID_MANIFEST)
        if byte_count < 0:
            raise ExportVerifyError(INVALID_MANIFEST)
        if not isinstance(sha256, str) or not sha256.startswith("sha256:"):
            raise ExportVerifyError(INVALID_MANIFEST)
        digest = sha256.removeprefix("sha256:")
        if not _is_hex_digest(digest):
            raise ExportVerifyError(INVALID_MANIFEST)
        seen.add(path)
        listed.append(BundleFile(path, byte_count, sha256))
    return tuple(listed)


def _safe_relative(path: str) -> bool:
    relative = PurePosixPath(path)
    if relative.is_absolute() or path.startswith("/") or "\\" in path:
        return False
    parts = relative.parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        return False
    return relative.as_posix() == path


def _present_files(root: Path) -> set[str]:
    found: set[str] = set()
    for path in root.rglob("*"):
        if path.is_symlink():
            relative = path.relative_to(root).as_posix()
            found.add(relative)
            continue
        if path.is_file():
            found.add(path.relative_to(root).as_posix())
    return found


def _verify_listed_file(
    root: Path, item: BundleFile, problems: list[str]
) -> VerifiedFile:
    target = root / item.path
    if target.is_symlink() or not target.is_file():
        problems.append(f"Listed file is missing: {item.path}")
        return VerifiedFile(
            path=item.path,
            byte_count=0,
            sha256="",
            recorded_byte_count=item.byte_count,
            recorded_sha256=item.sha256,
            match=False,
        )
    try:
        data = target.read_bytes()
    except OSError:
        problems.append(f"Listed file is missing: {item.path}")
        return VerifiedFile(
            path=item.path,
            byte_count=0,
            sha256="",
            recorded_byte_count=item.byte_count,
            recorded_sha256=item.sha256,
            match=False,
        )
    digest = hash_value(data)
    match = digest == item.sha256 and len(data) == item.byte_count
    if len(data) != item.byte_count:
        problems.append(f"Byte count mismatch: {item.path}")
    if digest != item.sha256:
        problems.append(f"Hash mismatch: {item.path}")
    return VerifiedFile(
        path=item.path,
        byte_count=len(data),
        sha256=digest,
        recorded_byte_count=item.byte_count,
        recorded_sha256=item.sha256,
        match=match,
    )
