"""Project directory: manifest, content-addressed originals, SQLite records.

The store is optional. Callers that never open a project keep their
in-memory records. This module does not import Qt, does not rank joins,
and does not write an export or a model cache.

``init_project`` and ``open_project`` ask ``prw.syncroot`` about the project
path. An export directory or a model-cache path is checked only when the
caller passes it. A match warns. It does not refuse.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from prw.identity import (
    canonical_json,
    canonical_json_bytes,
    hash_value,
    nofollow_flag,
    require_hash,
    write_new_file,
)
from prw.migrate import (
    SCHEMA_V1,
    SCHEMA_V2,
    SCHEMA_V3,
    expected_schema_sql,
    migrate,
    migrate_1_to_2,
    migrate_2_to_3,
    migrate_3_to_4,
    schema_sql,
    user_version,
)
from prw.schema import (
    LAYOUT_DIRECTORIES,
    MANIFEST_NAME,
    ORIGINALS_DIR,
    RECORDS_DB,
    SCHEMA_VERSION,
    TABLES_BY_NAME,
    Column,
    StoreError,
    Table,
    origin_description_for,
)
from prw.syncroot import (
    NO_MATCH_MESSAGE,
    Platform,
    SyncRootMatch,
    detect,
    warning_message,
)

_HEX_NAME = re.compile(r"^[0-9a-f]{64}\Z")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}\Z")
NO_RESTRICTION_NOTE = "No restriction note is stored."
_OPEN_SCHEMA_VERSIONS = frozenset({SCHEMA_V1, SCHEMA_V2, SCHEMA_V3, SCHEMA_VERSION})

SyncRole = Literal["project", "export", "model-cache"]
SqlValue = str | int | float | None


@dataclass(frozen=True, slots=True)
class SyncNotice:
    """One sync-root check. ``provider`` is absent when nothing matched."""

    role: SyncRole
    path: str
    message: str
    provider: str | None = None


def sync_notices(
    project: Path,
    *,
    home: Path,
    env: Mapping[str, str],
    platform: Platform,
    export_dir: Path | None = None,
    model_cache: Path | None = None,
) -> tuple[SyncNotice, ...]:
    """Check the project path, and the extra paths when they were passed."""
    checks: tuple[tuple[SyncRole, Path], ...] = (("project", project),)
    if export_dir is not None:
        checks = (*checks, ("export", export_dir))
    if model_cache is not None:
        checks = (*checks, ("model-cache", model_cache))
    notices: list[SyncNotice] = []
    for role, raw in checks:
        match = detect(raw, home=home, env=env, platform=platform)
        notices.append(_notice(role, raw, match))
    return tuple(notices)


def init_project(
    path: Path,
    *,
    home: Path,
    env: Mapping[str, str],
    platform: Platform,
    project_id: uuid.UUID | None = None,
    export_dir: Path | None = None,
    model_cache: Path | None = None,
) -> ProjectStore:
    """Create a schema-version-4 project in an empty directory."""
    notices = sync_notices(
        path,
        home=home,
        env=env,
        platform=platform,
        export_dir=export_dir,
        model_cache=model_cache,
    )
    try:
        return _init_project(path, project_id, notices)
    except StoreError as exc:
        raise StoreError(str(exc), notices) from exc
    except (OSError, ValueError) as exc:
        raise StoreError(str(exc), notices) from exc


def open_project(
    path: Path,
    *,
    home: Path,
    env: Mapping[str, str],
    platform: Platform,
    export_dir: Path | None = None,
    model_cache: Path | None = None,
) -> ProjectStore:
    """Open a project. Schema versions 1, 2, and 3 migrate to schema version 4."""
    notices = sync_notices(
        path,
        home=home,
        env=env,
        platform=platform,
        export_dir=export_dir,
        model_cache=model_cache,
    )
    try:
        return _open_project(path, notices)
    except StoreError as exc:
        raise StoreError(str(exc), notices) from exc
    except (OSError, ValueError) as exc:
        raise StoreError(str(exc), notices) from exc


class ProjectStore:
    """One open project directory."""

    def __init__(
        self,
        root: Path,
        connection: sqlite3.Connection,
        notices: tuple[SyncNotice, ...],
        project_id: str,
    ) -> None:
        self.root = root
        self.connection = connection
        self.notices = notices
        self.project_id = project_id

    def close(self) -> None:
        """Close the database handle."""
        self.connection.close()

    def insert(self, table: str, row: Mapping[str, object]) -> None:
        """Insert one row. The same bytes are a no-op. Different bytes are refused."""
        spec = _require_table(table)
        bound = _bind_row(spec, row)
        row_id = bound["id"]
        if not isinstance(row_id, str):
            raise StoreError(f"{table}.id is a UUID.")
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            existing = _read_bound(self.connection, spec, row_id)
            if existing is None:
                _insert_bound(self.connection, spec, bound)
            elif existing != bound:
                raise StoreError(
                    f"{table} {bound['id']} is already stored with different content."
                )
            self.connection.execute("COMMIT")
        except Exception:
            self.connection.execute("ROLLBACK")
            raise

    def fetch(self, table: str, row_id: str) -> dict[str, object] | None:
        """Return one row, with absent fields omitted, or ``None``."""
        spec = _require_table(table)
        bound = _read_bound(self.connection, spec, _require_uuid(row_id, "id"))
        if bound is None:
            return None
        return _public_row(spec, bound)

    def list_rows(self, table: str) -> tuple[dict[str, object], ...]:
        """Return every row in insertion order, with absent fields omitted."""
        spec = _require_table(table)
        rows = self.connection.execute(
            f'SELECT "id" FROM "{spec.name}" ORDER BY rowid'
        ).fetchall()
        listed: list[dict[str, object]] = []
        for item in rows:
            row_id = item[0]
            if not isinstance(row_id, str):
                raise StoreError(f"{table}.id is a UUID.")
            fetched = self.fetch(table, row_id)
            if fetched is None:
                raise StoreError(f"A listed {table} row is missing.")
            listed.append(fetched)
        return tuple(listed)

    def store_original(self, data: bytes) -> str:
        """Write ``data`` under ``originals/`` and return the relative path.

        The file name is the lowercase SHA-256 hex digest. A second write of
        the same bytes keeps the file. The path does not encode a join, a
        page, or a reading.
        """
        if not isinstance(data, bytes):
            raise StoreError("Original bytes are bytes.")
        digest = hashlib.sha256(data).hexdigest()
        relative = f"{ORIGINALS_DIR}/{digest}"
        destination = self.root / ORIGINALS_DIR / digest
        if destination.is_symlink():
            raise StoreError("An original path is not a symlink.")
        if destination.exists():
            if destination.read_bytes() != data:
                raise StoreError("The original file does not match its hash.")
            return relative
        write_new_file(destination, data)
        return relative

    def read_original(self, relative_path: str) -> bytes:
        """Return the bytes at an ``originals/`` path inside this project."""
        path = _original_file(self.root, relative_path)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != path.name:
            raise StoreError(f"{relative_path} does not match its content hash.")
        return data

    def verify(self) -> tuple[str, ...]:
        """Return problems. An empty tuple means the project checks out."""
        problems: list[str] = []
        problems.extend(_verify_layout(self.root))
        problems.extend(_verify_manifest(self.root, self.project_id))
        if user_version(self.connection) != SCHEMA_VERSION:
            problems.append("records.sqlite user_version is not 4.")
        if schema_sql(self.connection) != expected_schema_sql():
            problems.append("records.sqlite schema is not version 4.")
        problems.extend(_verify_original_files(self.root))
        problems.extend(_verify_source_rows(self.connection, self.root))
        return tuple(problems)

    def append_restriction_note(self, note: str) -> dict[str, object]:
        """Append one restriction-note row and return it.

        An empty note is refused. Clearing a stored note is out of scope.
        """
        if not isinstance(note, str) or note == "":
            raise StoreError("An empty restriction note is refused.")
        row: dict[str, object] = {
            "id": str(uuid.uuid4()),
            "note": note,
            "recorded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        self.insert("restriction_note", row)
        return row

    def current_restriction_note(self) -> dict[str, object] | None:
        """Return the latest restriction-note row, or ``None`` when none is stored.

        The current note is the latest row by ``recorded_at``, then by ``id``.
        """
        found = self.connection.execute(
            'SELECT "id" FROM "restriction_note" '
            'ORDER BY "recorded_at" DESC, "id" DESC LIMIT 1'
        ).fetchone()
        if found is None:
            return None
        row_id = found[0]
        if not isinstance(row_id, str):
            raise StoreError("restriction_note.id is a UUID.")
        stored = self.fetch("restriction_note", row_id)
        if stored is None:
            raise StoreError("The current restriction note is missing.")
        return stored


def _notice(role: SyncRole, path: Path, match: SyncRootMatch | None) -> SyncNotice:
    resolved = str(path.resolve())
    if match is None:
        return SyncNotice(role, resolved, NO_MATCH_MESSAGE)
    return SyncNotice(role, resolved, warning_message(match), match.provider)


def _init_project(
    path: Path,
    project_id: uuid.UUID | None,
    notices: tuple[SyncNotice, ...],
) -> ProjectStore:
    if path.exists() and path.is_symlink():
        raise StoreError("The project path is not a symlink.")
    if path.exists():
        if not path.is_dir():
            raise StoreError("The project path is not a directory.")
        if any(path.iterdir()):
            raise StoreError("The project directory is not empty.")
    else:
        path.mkdir(parents=True)
    identity = uuid.uuid4() if project_id is None else project_id
    if not isinstance(identity, uuid.UUID):
        raise StoreError("project_id is a UUID.")
    root = path.resolve()
    payload = {"project_id": str(identity), "schema_version": SCHEMA_VERSION}
    write_new_file(
        root / MANIFEST_NAME,
        canonical_json_bytes(payload) + b"\n",
    )
    for name in LAYOUT_DIRECTORIES:
        (root / name).mkdir()
    connection = _connect(root / RECORDS_DB)
    try:
        migrate(connection)
    except Exception:
        connection.close()
        raise
    return ProjectStore(root, connection, notices, str(identity))


def _open_project(path: Path, notices: tuple[SyncNotice, ...]) -> ProjectStore:
    if not path.is_dir():
        raise StoreError("The project path is not a directory.")
    root = path.resolve()
    project_id, manifest_version = _read_manifest(root)
    if manifest_version not in _OPEN_SCHEMA_VERSIONS:
        raise StoreError("manifest.json schema_version is not 1, 2, 3, or 4.")
    database = root / RECORDS_DB
    if not database.is_file():
        raise StoreError("The project has no records.sqlite.")
    connection = _connect(database)
    try:
        _migrate_open(connection, root, project_id)
    except Exception:
        connection.close()
        raise
    return ProjectStore(root, connection, notices, project_id)


def _migrate_open(connection: sqlite3.Connection, root: Path, project_id: str) -> None:
    version = user_version(connection)
    if version == SCHEMA_V1:
        migrate_1_to_2(connection)
        version = SCHEMA_V2
    if version == SCHEMA_V2:
        migrate_2_to_3(connection)
        version = SCHEMA_V3
    if version == SCHEMA_V3:
        migrate_3_to_4(connection)
        _overwrite_manifest(root, project_id)
        return
    if version == SCHEMA_VERSION:
        if schema_sql(connection) != expected_schema_sql():
            raise StoreError("records.sqlite schema is not version 4.")
        if _read_manifest(root)[1] != SCHEMA_VERSION:
            _overwrite_manifest(root, project_id)
        return
    raise StoreError(f"Schema version {version} has no migration.")


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, isolation_level=None)
    connection.row_factory = sqlite3.Row
    return connection


def _require_table(name: str) -> Table:
    try:
        return TABLES_BY_NAME[name]
    except KeyError as exc:
        raise StoreError(f"{name} is not a stored table.") from exc


def _bind_row(table: Table, row: Mapping[str, object]) -> dict[str, SqlValue]:
    if "id" not in row:
        raise StoreError(f"{table.name}.id is required.")
    known = {column.name for column in table.columns}
    unknown = set(row) - known - {"id"}
    if unknown:
        names = ", ".join(sorted(unknown))
        raise StoreError(f"{table.name} has no field {names}.")
    bound: dict[str, SqlValue] = {"id": _require_uuid(row["id"], f"{table.name}.id")}
    parsed: dict[str, object] = {}
    for column in table.columns:
        if column.name not in row or row[column.name] is None:
            if column.required:
                raise StoreError(f"{table.name}.{column.name} is required.")
            continue
        value = _bind_value(table, column, row[column.name])
        bound[column.name] = value
        parsed[column.name] = row[column.name]
    _check_table(table, bound, parsed)
    return bound


def _bind_value(table: Table, column: Column, value: object) -> SqlValue:
    name = f"{table.name}.{column.name}"
    if column.kind == "uuid":
        return _require_uuid(value, name)
    if column.kind == "text":
        return _require_stored_text(table, column, value, name)
    if column.kind == "digest":
        return _require_digest(value, name)
    if column.kind == "hash":
        return _require_hash_token(value, name)
    if column.kind == "timestamp":
        return _require_timestamp(value, name)
    if column.kind == "int":
        return _require_int(value, name)
    if column.kind == "real":
        return _require_real(value, name)
    if column.kind == "bool":
        if not isinstance(value, bool):
            raise StoreError(f"{name} is a boolean.")
        return 1 if value else 0
    if column.kind == "json":
        return _require_json(value, name)
    raise StoreError(f"{name} has an unknown column kind.")


def _check_table(
    table: Table,
    bound: Mapping[str, SqlValue],
    parsed: Mapping[str, object],
) -> None:
    if table.name == "coordinate_frame":
        _check_frame(bound, parsed)
    elif table.name == "algorithm_run":
        _check_run(bound)
    elif table.name == "provenance_envelope":
        _check_envelope(bound)
    elif table.name == "source_image":
        _check_source_image(bound)
    elif table.name == "grapheme_hypothesis":
        _check_position(bound)
    elif table.name == "reading_hypothesis":
        _check_reading_revision(bound)
    elif table.name == "assembly_hypothesis":
        _check_assembly_revision(bound)
    elif table.name == "working_reconstruction":
        _check_working_reconstruction(parsed)


def _check_frame(bound: Mapping[str, SqlValue], parsed: Mapping[str, object]) -> None:
    kind = bound["kind"]
    if not isinstance(kind, str):
        raise StoreError("coordinate_frame.kind is text.")
    expected_unit = "px" if kind == "source_pixels" else "mm"
    if bound["unit"] != expected_unit:
        raise StoreError("The frame unit is px for source_pixels and mm otherwise.")
    if bound["origin_description"] != origin_description_for(kind):
        raise StoreError("The origin description repeats ADR-0011.")
    cited = bound.get("establishing_outline_revision_id")
    if kind == "fragment_local_mm" and cited is None:
        raise StoreError(
            "fragment_local_mm cites the outline revision that establishes it."
        )
    if kind != "fragment_local_mm" and cited is not None:
        raise StoreError(
            "establishing_outline_revision_id is set only for fragment_local_mm."
        )
    origin = parsed["origin"]
    if (
        not isinstance(origin, Sequence)
        or isinstance(origin, str | bytes)
        or len(origin) != 2
    ):
        raise StoreError("coordinate_frame.origin is a coordinate pair.")
    for item in origin:
        if isinstance(item, bool) or not isinstance(item, int | float):
            raise StoreError("coordinate_frame.origin is a coordinate pair.")
        if isinstance(item, float) and not math.isfinite(item):
            raise StoreError("coordinate_frame.origin is a coordinate pair.")


def _check_run(bound: Mapping[str, SqlValue]) -> None:
    status = bound["status"]
    attempt = bound.get("attempt_id")
    if status == "completed" and attempt is not None:
        raise StoreError("A completed run has no attempt_id.")
    if status in {"cancelled", "failed"} and attempt is None:
        raise StoreError("A cancelled or failed run includes attempt_id.")


def _check_envelope(bound: Mapping[str, SqlValue]) -> None:
    blob = bound["parameter_blob"]
    digest = bound["parameter_hash"]
    if not isinstance(blob, str) or not isinstance(digest, str):
        raise StoreError("parameter_blob is canonical JSON.")
    try:
        parsed = json.loads(blob)
    except json.JSONDecodeError as exc:
        raise StoreError("parameter_blob is canonical JSON.") from exc
    if not isinstance(parsed, dict) or canonical_json(parsed) != blob:
        raise StoreError("parameter_blob is canonical JSON.")
    if digest != hash_value(blob.encode("utf-8")):
        raise StoreError("parameter_hash is the SHA-256 of parameter_blob.")
    hashes = bound["source_hashes"]
    if not isinstance(hashes, str):
        raise StoreError("source_hashes is a JSON array of sha256: digests.")
    loaded = json.loads(hashes)
    if not isinstance(loaded, list) or any(not _is_digest(item) for item in loaded):
        raise StoreError("source_hashes is a JSON array of sha256: digests.")


def _check_source_image(bound: Mapping[str, SqlValue]) -> None:
    content_hash = bound["content_hash"]
    storage_path = bound["storage_path"]
    if not isinstance(content_hash, str) or not isinstance(storage_path, str):
        raise StoreError("storage_path is originals/ plus the content digest.")
    digest = content_hash.removeprefix("sha256:")
    if storage_path != f"{ORIGINALS_DIR}/{digest}":
        raise StoreError("storage_path is originals/ plus the content digest.")
    for name in ("byte_length", "pixel_width", "pixel_height"):
        value = bound[name]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise StoreError(f"source_image.{name} is a non-negative integer.")


def _check_reading_revision(bound: Mapping[str, SqlValue]) -> None:
    if "supersedes_id" not in bound:
        return
    if bound.get("producer") != "human" or "run_id" in bound:
        raise StoreError("A reading revision has producer human and no run.")


def _check_assembly_revision(bound: Mapping[str, SqlValue]) -> None:
    present = [
        name for name in ("supersedes_id", "operator_id", "session_id") if name in bound
    ]
    if not present:
        return
    if len(present) != 3:
        raise StoreError(
            "An assembly revision sets supersedes_id, operator_id, "
            "and session_id together."
        )
    if bound.get("producer") != "human" or "run_id" in bound:
        raise StoreError("An assembly revision has producer human and no run.")


def _check_working_reconstruction(parsed: Mapping[str, object]) -> None:
    name = parsed["name"]
    if (
        not isinstance(name, str)
        or name != name.strip()
        or "\n" in name
        or "\r" in name
    ):
        raise StoreError("working_reconstruction.name is one line of text.")
    chosen = parsed.get("chosen_reading_ids")
    if chosen is None:
        return
    if isinstance(chosen, str) or not isinstance(chosen, Sequence):
        raise StoreError(
            "working_reconstruction.chosen_reading_ids is a list of UUIDs."
        )
    for item in chosen:
        _require_uuid(item, "working_reconstruction.chosen_reading_ids")


def _check_position(bound: Mapping[str, SqlValue]) -> None:
    position = bound["position"]
    if isinstance(position, bool) or not isinstance(position, int) or position < 0:
        raise StoreError("A grapheme position is a zero-based index.")


def _insert_bound(
    connection: sqlite3.Connection,
    table: Table,
    bound: Mapping[str, SqlValue],
) -> None:
    names = ["id", *[column.name for column in table.columns if column.name in bound]]
    columns = ", ".join(f'"{name}"' for name in names)
    marks = ", ".join("?" for _ in names)
    connection.execute(
        f'INSERT INTO "{table.name}" ({columns}) VALUES ({marks})',
        tuple(bound[name] for name in names),
    )


def _read_bound(
    connection: sqlite3.Connection,
    table: Table,
    row_id: str,
) -> dict[str, SqlValue] | None:
    names = ["id", *[column.name for column in table.columns]]
    selected = ", ".join(f'"{name}"' for name in names)
    row = connection.execute(
        f'SELECT {selected} FROM "{table.name}" WHERE "id" = ?',
        (row_id,),
    ).fetchone()
    if row is None:
        return None
    bound: dict[str, SqlValue] = {}
    for name in names:
        value = row[name]
        if value is None:
            continue
        if isinstance(value, str | int | float) and not isinstance(value, bool):
            bound[name] = value
            continue
        raise StoreError(f"{table.name}.{name} came back as an unexpected type.")
    return bound


def _public_row(table: Table, bound: Mapping[str, SqlValue]) -> dict[str, object]:
    public: dict[str, object] = {}
    kinds = {column.name: column.kind for column in table.columns}
    kinds["id"] = "uuid"
    for name, value in bound.items():
        kind = kinds[name]
        if kind == "bool":
            public[name] = value == 1
        elif kind == "json" and isinstance(value, str):
            public[name] = json.loads(value)
        else:
            public[name] = value
    return public


def _read_manifest(root: Path) -> tuple[str, int]:
    path = root / MANIFEST_NAME
    if not path.is_file():
        raise StoreError("The project has no manifest.json.")
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise StoreError("manifest.json is not readable JSON.") from exc
    if not isinstance(loaded, dict):
        raise StoreError("manifest.json is a JSON object.")
    if set(loaded) != {"project_id", "schema_version"}:
        raise StoreError("manifest.json records project_id and schema_version.")
    schema_version = loaded["schema_version"]
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        raise StoreError("manifest.json schema_version is 1, 2, 3, or 4.")
    if schema_version not in _OPEN_SCHEMA_VERSIONS:
        raise StoreError("manifest.json schema_version is not 1, 2, 3, or 4.")
    project_id = loaded["project_id"]
    if not isinstance(project_id, str):
        raise StoreError("manifest.json project_id is a UUID.")
    _require_uuid(project_id, "project_id")
    return project_id, schema_version


def _load_manifest(root: Path) -> str:
    project_id, schema_version = _read_manifest(root)
    if schema_version != SCHEMA_VERSION:
        raise StoreError("manifest.json schema_version is not 4.")
    return project_id


def _overwrite_manifest(root: Path, project_id: str) -> None:
    path = root / MANIFEST_NAME
    payload = (
        canonical_json_bytes(
            {"project_id": project_id, "schema_version": SCHEMA_VERSION}
        )
        + b"\n"
    )
    try:
        fd = os.open(path, os.O_WRONLY | nofollow_flag())
    except OSError as exc:
        raise StoreError("manifest.json cannot be updated.") from exc
    try:
        os.ftruncate(fd, 0)
        written = os.write(fd, payload)
    finally:
        os.close(fd)
    if written != len(payload):
        raise StoreError("manifest.json cannot be updated.")


def _verify_layout(root: Path) -> tuple[str, ...]:
    problems: list[str] = []
    for name in LAYOUT_DIRECTORIES:
        path = root / name
        if path.is_symlink() or not path.is_dir():
            problems.append(f"{name}/ is not a directory.")
    return tuple(problems)


def _verify_manifest(root: Path, project_id: str) -> tuple[str, ...]:
    try:
        stored = _load_manifest(root)
    except StoreError as exc:
        return (str(exc),)
    if stored != project_id:
        return ("manifest.json project_id does not match the open project.",)
    return ()


def _verify_original_files(root: Path) -> tuple[str, ...]:
    problems: list[str] = []
    originals = root / ORIGINALS_DIR
    if not originals.is_dir():
        return ("originals/ is not a directory.",)
    for path in sorted(originals.iterdir()):
        relative = f"{ORIGINALS_DIR}/{path.name}"
        if path.is_symlink() or not path.is_file():
            problems.append(f"{relative} is not a file.")
            continue
        if _HEX_NAME.fullmatch(path.name) is None:
            problems.append(f"{relative} is not a content hash.")
            continue
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != path.name:
            problems.append(f"{relative} does not match its content hash.")
    return tuple(problems)


def _verify_source_rows(connection: sqlite3.Connection, root: Path) -> tuple[str, ...]:
    problems: list[str] = []
    rows = connection.execute(
        'SELECT "content_hash", "byte_length", "storage_path" FROM "source_image"'
    ).fetchall()
    for content_hash, byte_length, storage_path in rows:
        if not isinstance(storage_path, str) or not isinstance(content_hash, str):
            problems.append("A source image row is missing its hash or path.")
            continue
        try:
            path = _original_file(root, storage_path)
        except StoreError as exc:
            problems.append(str(exc))
            continue
        data = path.read_bytes()
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        if digest != content_hash or len(data) != byte_length:
            problems.append(f"{storage_path} does not match the source image row.")
    return tuple(problems)


def _original_file(root: Path, relative_path: str) -> Path:
    prefix = f"{ORIGINALS_DIR}/"
    if not relative_path.startswith(prefix) or "/" in relative_path[len(prefix) :]:
        raise StoreError("An original path stays inside originals/.")
    name = relative_path[len(prefix) :]
    if _HEX_NAME.fullmatch(name) is None:
        raise StoreError("An original path is a content hash.")
    path = root / ORIGINALS_DIR / name
    if path.is_symlink() or not path.is_file():
        raise StoreError(f"{relative_path} is not a stored original.")
    return path


def _require_uuid(value: object, name: str) -> str:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, str):
        try:
            parsed = uuid.UUID(value)
        except ValueError as exc:
            raise StoreError(f"{name} is a UUID.") from exc
        if str(parsed) != value.lower():
            raise StoreError(f"{name} is a UUID.")
        return str(parsed)
    raise StoreError(f"{name} is a UUID.")


def _require_stored_text(
    table: Table,
    column: Column,
    value: object,
    name: str,
) -> str:
    if not isinstance(value, str):
        raise StoreError(f"{name} is text.")
    if column.vocabulary and value not in column.vocabulary:
        allowed = ", ".join(column.vocabulary)
        raise StoreError(f"{name} is one of {allowed}.")
    allow_empty = table.name == "grapheme_hypothesis" and column.name == "text"
    if value == "" and not allow_empty:
        raise StoreError(f"{name} is text.")
    if _stored_as_nfc(table.name, column.name) and (
        unicodedata.normalize("NFC", value) != value
    ):
        raise StoreError(f"{name} is stored in Unicode NFC.")
    return value


def _stored_as_nfc(table: str, column: str) -> bool:
    return (table == "grapheme_hypothesis" and column == "text") or (
        table == "scholarly_restoration" and column == "supplied_content"
    )


def _require_digest(value: object, name: str) -> str:
    if not isinstance(value, str) or _DIGEST.fullmatch(value) is None:
        raise StoreError(f"{name} is 'sha256:' plus lowercase hexadecimal.")
    return value


def _require_hash_token(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise StoreError(f"{name} is a hash value.")
    try:
        return require_hash(value)
    except ValueError as exc:
        raise StoreError(str(exc)) from exc


def _require_timestamp(value: object, name: str) -> str:
    if not isinstance(value, str) or value == "":
        raise StoreError(f"{name} is UTC ISO-8601.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise StoreError(f"{name} is UTC ISO-8601.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise StoreError(f"{name} is UTC ISO-8601.")
    return value


def _require_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise StoreError(f"{name} is an integer.")
    return value


def _require_real(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise StoreError(f"{name} is a finite number.")
    if isinstance(value, float) and not math.isfinite(value):
        raise StoreError(f"{name} is a finite number.")
    return float(value)


def _require_json(value: object, name: str) -> str:
    try:
        text = canonical_json(value)
    except (TypeError, ValueError) as exc:
        raise StoreError(f"{name} is canonical JSON.") from exc
    return text


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None
