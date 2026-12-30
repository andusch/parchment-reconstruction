"""Schema version 4: frozen earlier DDL, migrations, append-only rows."""

import hashlib
import json
import sqlite3
import uuid
from pathlib import Path

import pytest

from prw.identity import canonical_json, canonical_json_bytes, hash_value
from prw.migrate import (
    application_tables,
    expected_schema_sql,
    expected_v1_schema_sql,
    expected_v2_schema_sql,
    expected_v3_schema_sql,
    migrate,
    migrate_0_to_1,
    migrate_1_to_2,
    migrate_2_to_3,
    schema_sql,
    user_version,
)
from prw.schema import (
    ENTITY_TABLES,
    HYPOTHESIS_TABLES,
    LAYOUT_DIRECTORIES,
    MANIFEST_NAME,
    RECORDS_DB,
    SCHEMA_VERSION,
    TABLES_BY_NAME,
    Column,
    StoreError,
)
from prw.schema_v1 import V1_STATEMENTS
from prw.schema_v2 import V2_STATEMENTS
from prw.store import NO_RESTRICTION_NOTE, init_project, open_project

_HOME_ENV: dict[str, str] = {}
_ROW_ID = "00000000-0000-4000-8000-000000000001"
_DIGEST = "sha256:" + "ab" * 32


def _open_kwargs(home: Path) -> dict[str, object]:
    return {"home": home, "env": _HOME_ENV, "platform": "linux"}


def _sample(table_name: str) -> dict[str, object]:
    table = TABLES_BY_NAME[table_name]
    row: dict[str, object] = {"id": _ROW_ID}
    for column in table.columns:
        if not column.required:
            continue
        row[column.name] = _sample_value(table_name, column)
    return row


def _sample_value(table_name: str, column: Column) -> object:
    if column.vocabulary:
        if table_name == "coordinate_frame" and column.name == "unit":
            return "px"
        return column.vocabulary[0]
    if column.kind == "uuid":
        return _ROW_ID
    if column.kind == "digest":
        if table_name == "provenance_envelope" and column.name == "parameter_hash":
            return hash_value(b"{}")
        return _DIGEST
    if column.kind == "hash":
        return "absent"
    if column.kind == "timestamp":
        return "2020-01-01T00:00:00+00:00"
    if column.kind == "int":
        return 0
    if column.kind == "real":
        return 1.0
    if column.kind == "bool":
        return False
    if column.kind == "json":
        if column.name == "origin":
            return [0, 0]
        if column.name == "source_hashes":
            return [_DIGEST]
        return []
    if table_name == "coordinate_frame" and column.name == "origin_description":
        return "Top-left pixel"
    if table_name == "provenance_envelope" and column.name == "parameter_blob":
        return "{}"
    if table_name == "source_image" and column.name == "storage_path":
        return "originals/" + "ab" * 32
    return "text"


_V1_DDL_SHA256 = "1e6f7d59c0f6d320ad3971807dd0b7a804f00cfc54474c6713f8836e00da01ef"
_V2_DDL_SHA256 = "c230f1df01b9048d881c744c2c65b5c3d66b36d399aa69632b5a5eabedc360c4"


def _create_sql(statements: tuple[str, ...], name: str) -> str:
    prefix = f'CREATE TABLE "{name}"'
    matches = [statement for statement in statements if statement.startswith(prefix)]
    assert len(matches) == 1
    return matches[0]


def test_schema_version_2_adds_the_accepted_fields_and_keeps_version_1_frozen() -> None:
    digest = hashlib.sha256("\n".join(V1_STATEMENTS).encode()).hexdigest()
    assert digest == _V1_DDL_SHA256
    assert SCHEMA_VERSION == 4
    assert len(ENTITY_TABLES) == 28
    assert "working_reconstruction" in ENTITY_TABLES
    assert "working_reconstruction" not in "\n".join(V1_STATEMENTS)
    assert "restriction_note" in ENTITY_TABLES
    assert "restriction_note" not in "\n".join(V1_STATEMENTS)
    assert "restriction_note" not in "\n".join(V2_STATEMENTS)
    reading = {column.name for column in TABLES_BY_NAME["reading_hypothesis"].columns}
    assembly = {column.name for column in TABLES_BY_NAME["assembly_hypothesis"].columns}
    outline = {
        column.name for column in TABLES_BY_NAME["fragment_outline_revision"].columns
    }
    v1_reading = _create_sql(V1_STATEMENTS, "reading_hypothesis")
    v1_assembly = _create_sql(V1_STATEMENTS, "assembly_hypothesis")
    assert "supersedes_id" in reading
    assert "text_line_id" in reading
    assert "supersedes_id" not in v1_reading
    assert "text_line_id" not in v1_reading
    assert "operator_id" in assembly
    assert "session_id" in assembly
    assert "supersedes_id" in assembly
    assert "operator_id" not in v1_assembly
    assert "session_id" not in v1_assembly
    assert "supersedes_id" not in v1_assembly
    assert "supersedes_id" in outline
    assert "position" in {
        column.name for column in TABLES_BY_NAME["grapheme_hypothesis"].columns
    }
    fragment = {column.name for column in TABLES_BY_NAME["fragment"].columns}
    assert "project_id" in fragment
    assert "origin" in {
        column.name for column in TABLES_BY_NAME["coordinate_frame"].columns
    }
    assert set(HYPOTHESIS_TABLES) == {
        "diagnostic_record",
        "rigid_transform",
        "fragment_outline_revision",
        "edge_arc",
        "join_hypothesis",
        "assembly_hypothesis",
        "gap_region",
        "text_line_hypothesis",
        "text_line_order",
        "reading_hypothesis",
        "grapheme_hypothesis",
        "validation_decision",
        "status_event",
        "scholarly_restoration",
        "working_reconstruction",
    }


def test_migrate_0_to_1_from_a_frozen_empty_database_matches_a_built_project(
    tmp_path: Path,
) -> None:
    """Version 0 is an empty database: user_version 0 and no application tables."""
    frozen = tmp_path / "v0.sqlite"
    connection = sqlite3.connect(frozen, isolation_level=None)
    assert user_version(connection) == 0
    assert application_tables(connection) == ()
    migrate_0_to_1(connection)
    home = tmp_path / "home"
    home.mkdir()
    built = init_project(tmp_path / "built", **_open_kwargs(home))
    try:
        assert user_version(connection) == 1
        assert schema_sql(connection) == expected_v1_schema_sql()
        assert user_version(built.connection) == 4
        assert schema_sql(built.connection) == expected_schema_sql()
        migrated = connection.execute(
            'SELECT "version", "name" FROM "schema_migration"'
        ).fetchall()
        built_rows = built.connection.execute(
            'SELECT "version", "name" FROM "schema_migration"'
        ).fetchall()
        assert [tuple(row) for row in migrated] == [(1, "migrate_0_to_1")]
        assert [tuple(row) for row in built_rows] == [
            (1, "migrate_0_to_1"),
            (2, "migrate_1_to_2"),
            (3, "migrate_2_to_3"),
            (4, "migrate_3_to_4"),
        ]
        assert migrate(built.connection) == 4
        count = built.connection.execute(
            'SELECT COUNT(*) FROM "schema_migration"'
        ).fetchone()
        assert count is not None
        assert tuple(count) == (4,)
    finally:
        built.close()
        connection.close()


def test_migrate_0_to_1_refuses_a_non_empty_version_0_and_a_built_version_1(
    tmp_path: Path,
) -> None:
    occupied = sqlite3.connect(tmp_path / "occupied.sqlite", isolation_level=None)
    occupied.execute('CREATE TABLE "leftover" ("id" TEXT PRIMARY KEY)')
    with pytest.raises(StoreError, match="no tables"):
        migrate_0_to_1(occupied)
    occupied.close()

    home = tmp_path / "home"
    home.mkdir()
    built = init_project(tmp_path / "built", **_open_kwargs(home))
    try:
        with pytest.raises(StoreError, match="schema version 0"):
            migrate_0_to_1(built.connection)
    finally:
        built.close()


def test_hypothesis_tables_reject_update_and_delete(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    project = init_project(tmp_path / "project", **_open_kwargs(home))
    try:
        for name in HYPOTHESIS_TABLES:
            project.insert(name, _sample(name))
            with pytest.raises(sqlite3.IntegrityError, match="rejects UPDATE"):
                project.connection.execute(f'UPDATE "{name}" SET "id" = "id"')
            with pytest.raises(sqlite3.IntegrityError, match="rejects DELETE"):
                project.connection.execute(f'DELETE FROM "{name}"')
            assert project.fetch(name, _ROW_ID) is not None
        with pytest.raises(sqlite3.IntegrityError, match="rejects UPDATE"):
            project.connection.execute('UPDATE "schema_migration" SET "name" = "name"')
        with pytest.raises(sqlite3.IntegrityError, match="rejects DELETE"):
            project.connection.execute('DELETE FROM "schema_migration"')
    finally:
        project.close()


def test_insert_is_idempotent_and_refuses_a_different_row(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    project = init_project(
        tmp_path / "project",
        project_id=uuid.UUID(_ROW_ID),
        **_open_kwargs(home),
    )
    try:
        row = _sample("fragment")
        project.insert("fragment", row)
        project.insert("fragment", dict(row))
        stored = project.fetch("fragment", _ROW_ID)
        assert stored == row
        changed = dict(row)
        changed["label"] = "other-label"
        with pytest.raises(StoreError, match="different content"):
            project.insert("fragment", changed)
        reading = _sample("reading_hypothesis")
        reading["not_a_field"] = _ROW_ID
        with pytest.raises(StoreError, match="no field"):
            project.insert("reading_hypothesis", reading)
        assert project.verify() == ()
        assert project.project_id == _ROW_ID
    finally:
        project.close()


def test_originals_are_content_addressed_and_verify_catches_a_change(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    project = init_project(tmp_path / "project", **_open_kwargs(home))
    try:
        data = b"synthetic-original"
        relative = project.store_original(data)
        assert relative == "originals/" + hashlib.sha256(data).hexdigest()
        assert project.read_original(relative) == data
        assert project.store_original(data) == relative
        assert project.verify() == ()
        for name in LAYOUT_DIRECTORIES:
            assert (project.root / name).is_dir()
        assert list((project.root / "exports").iterdir()) == []
        (project.root / relative).write_bytes(b"tampered")
        problems = project.verify()
        assert problems
        assert any("does not match" in item for item in problems)
    finally:
        project.close()


def test_sync_warning_does_not_refuse_and_does_not_create_export_or_cache(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    export_dir = home / "Dropbox" / "export-slot"
    model_cache = home / "Dropbox" / "model-cache"
    project = init_project(
        home / "Dropbox" / "folio",
        export_dir=export_dir,
        model_cache=model_cache,
        **_open_kwargs(home),
    )
    try:
        assert [notice.role for notice in project.notices] == [
            "project",
            "export",
            "model-cache",
        ]
        assert all(notice.provider == "Dropbox" for notice in project.notices)
        for notice in project.notices:
            assert "Unpublished images may upload" in notice.message
        assert (project.root / "manifest.json").is_file()
        assert (project.root / "records.sqlite").is_file()
    finally:
        project.close()
    assert not export_dir.exists()
    assert not model_cache.exists()

    plain = init_project(tmp_path / "plain", **_open_kwargs(home))
    try:
        assert plain.notices[0].provider is None
        assert plain.notices[0].message == (
            "No known sync folder detected. That does not make the folder safe."
        )
        reopened = open_project(plain.root, **_open_kwargs(home))
        try:
            assert reopened.notices[0].message == plain.notices[0].message
            assert reopened.verify() == ()
        finally:
            reopened.close()
    finally:
        plain.close()

    lookalike = init_project(home / "Dropboxes" / "folio", **_open_kwargs(home))
    try:
        assert lookalike.notices[0].provider is None
    finally:
        lookalike.close()


def test_init_refuses_a_non_empty_directory_and_still_reports_the_sync_check(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    occupied = home / "Dropbox" / "folio"
    occupied.mkdir(parents=True)
    (occupied / "marker").write_text("x", encoding="utf-8")
    with pytest.raises(StoreError, match="not empty") as caught:
        init_project(occupied, **_open_kwargs(home))
    assert caught.value.notices
    assert caught.value.notices[0].provider == "Dropbox"


def _v1_project(root: Path) -> sqlite3.Connection:
    """Build a schema version 1 directory from the frozen DDL, not from init."""
    root.mkdir()
    for name in LAYOUT_DIRECTORIES:
        (root / name).mkdir()
    manifest = {"project_id": _ROW_ID, "schema_version": 1}
    (root / MANIFEST_NAME).write_bytes(canonical_json_bytes(manifest) + b"\n")
    connection = sqlite3.connect(root / RECORDS_DB, isolation_level=None)
    for statement in V1_STATEMENTS:
        connection.execute(statement)
    connection.execute("PRAGMA user_version = 1")
    connection.execute(
        'INSERT INTO "schema_migration" ("version", "name") VALUES (1, ?)',
        ("migrate_0_to_1",),
    )
    return connection


def _sql_value(table_name: str, name: str, value: object) -> object:
    if name == "id":
        return value
    column = next(
        item for item in TABLES_BY_NAME[table_name].columns if item.name == name
    )
    if column.kind == "json":
        return canonical_json(value)
    if column.kind == "bool":
        return 1 if value else 0
    return value


def _insert_v1(connection: sqlite3.Connection, table_name: str) -> None:
    row = _sample(table_name)
    names = list(row)
    columns = ", ".join(f'"{name}"' for name in names)
    marks = ", ".join("?" for _ in names)
    connection.execute(
        f'INSERT INTO "{table_name}" ({columns}) VALUES ({marks})',
        tuple(_sql_value(table_name, name, row[name]) for name in names),
    )


def test_migrate_1_to_2_from_frozen_v1_ddl_keeps_rows_and_rejects_rewrites(
    tmp_path: Path,
) -> None:
    connection = _v1_project(tmp_path / "v1")
    _insert_v1(connection, "reading_hypothesis")
    _insert_v1(connection, "assembly_hypothesis")
    before = {
        name: connection.execute(f'SELECT * FROM "{name}"').fetchall()
        for name in ("reading_hypothesis", "assembly_hypothesis")
    }
    migrate_1_to_2(connection)
    try:
        assert user_version(connection) == 2
        assert schema_sql(connection) == expected_v2_schema_sql()
        assert "working_reconstruction" in application_tables(connection)
        assert "restriction_note" not in application_tables(connection)
        for name, rows in before.items():
            current = connection.execute(f'SELECT * FROM "{name}"').fetchall()
            assert len(current) == 1
            assert tuple(current[0])[: len(rows[0])] == tuple(rows[0])
            assert all(item is None for item in tuple(current[0])[len(rows[0]) :])
        with pytest.raises(sqlite3.IntegrityError, match="rejects UPDATE"):
            connection.execute('UPDATE "reading_hypothesis" SET "script" = "script"')
        names = connection.execute(
            'SELECT "version", "name" FROM "schema_migration" ORDER BY "version"'
        ).fetchall()
        assert [tuple(row) for row in names] == [
            (1, "migrate_0_to_1"),
            (2, "migrate_1_to_2"),
        ]
        with pytest.raises(StoreError, match="schema version 1"):
            migrate_1_to_2(connection)
    finally:
        connection.close()


def test_open_migrates_a_frozen_v1_project_and_a_revision_is_a_new_row(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "v1"
    connection = _v1_project(root)
    _insert_v1(connection, "reading_hypothesis")
    connection.close()
    project = open_project(root, **_open_kwargs(home))
    try:
        assert user_version(project.connection) == 4
        assert project.verify() == ()
        stored = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
        assert stored["schema_version"] == 4
        assert stored["project_id"] == _ROW_ID
        reading = project.fetch("reading_hypothesis", _ROW_ID)
        assert reading is not None
        assert "supersedes_id" not in reading
        assert "text_line_id" not in reading
        revised = _sample("reading_hypothesis")
        revised["id"] = "00000000-0000-4000-8000-000000000002"
        revised["supersedes_id"] = _ROW_ID
        revised["text_line_id"] = _ROW_ID
        project.insert("reading_hypothesis", revised)
        machine = _sample("reading_hypothesis")
        machine["id"] = "00000000-0000-4000-8000-000000000003"
        machine["producer"] = "machine"
        machine["run_id"] = _ROW_ID
        machine["supersedes_id"] = _ROW_ID
        with pytest.raises(StoreError, match="producer human and no run"):
            project.insert("reading_hypothesis", machine)
        assembly = _sample("assembly_hypothesis")
        assembly["supersedes_id"] = _ROW_ID
        with pytest.raises(StoreError, match="together"):
            project.insert("assembly_hypothesis", assembly)
        assembly["operator_id"] = "local-operator"
        assembly["session_id"] = "session-1"
        assembly["run_id"] = _ROW_ID
        with pytest.raises(StoreError, match="no run"):
            project.insert("assembly_hypothesis", assembly)
        del assembly["run_id"]
        project.insert("assembly_hypothesis", assembly)
        with pytest.raises(sqlite3.IntegrityError, match="rejects UPDATE"):
            project.connection.execute(
                'UPDATE "assembly_hypothesis" SET "producer" = "producer"'
            )
        named = _sample("working_reconstruction")
        project.insert("working_reconstruction", named)
        with pytest.raises(sqlite3.IntegrityError, match="rejects UPDATE"):
            project.connection.execute(
                'UPDATE "working_reconstruction" SET "name" = \'other\''
            )
        renamed = _sample("working_reconstruction")
        renamed["id"] = "00000000-0000-4000-8000-000000000004"
        renamed["name"] = "other name"
        renamed["supersedes_id"] = _ROW_ID
        project.insert("working_reconstruction", renamed)
        assert project.fetch("working_reconstruction", _ROW_ID) is not None
        assert (
            project.fetch("working_reconstruction", renamed["id"])["name"]
            == "other name"
        )
        bad_ids = _sample("working_reconstruction")
        bad_ids["id"] = "00000000-0000-4000-8000-000000000005"
        bad_ids["chosen_reading_ids"] = ["not-a-uuid"]
        with pytest.raises(StoreError, match="UUID"):
            project.insert("working_reconstruction", bad_ids)
    finally:
        project.close()


def _v2_project(root: Path) -> sqlite3.Connection:
    """Build a schema version 2 directory from the frozen DDL, not from init."""
    root.mkdir()
    for name in LAYOUT_DIRECTORIES:
        (root / name).mkdir()
    manifest = {"project_id": _ROW_ID, "schema_version": 2}
    (root / MANIFEST_NAME).write_bytes(canonical_json_bytes(manifest) + b"\n")
    connection = sqlite3.connect(root / RECORDS_DB, isolation_level=None)
    for statement in V2_STATEMENTS:
        connection.execute(statement)
    connection.execute("PRAGMA user_version = 2")
    connection.execute(
        'INSERT INTO "schema_migration" ("version", "name") VALUES (1, ?)',
        ("migrate_0_to_1",),
    )
    connection.execute(
        'INSERT INTO "schema_migration" ("version", "name") VALUES (2, ?)',
        ("migrate_1_to_2",),
    )
    return connection


def test_schema_version_3_adds_restriction_note_and_keeps_version_2_frozen() -> None:
    digest = hashlib.sha256("\n".join(V2_STATEMENTS).encode()).hexdigest()
    assert digest == _V2_DDL_SHA256
    assert expected_v2_schema_sql() == tuple(sorted(V2_STATEMENTS))
    columns = {column.name for column in TABLES_BY_NAME["restriction_note"].columns}
    assert columns == {"note", "recorded_at"}
    assert TABLES_BY_NAME["restriction_note"].hypothesis is False


def test_migrate_2_to_3_from_frozen_v2_ddl_keeps_rows_and_rejects_rewrites(
    tmp_path: Path,
) -> None:
    connection = _v2_project(tmp_path / "v2")
    connection.row_factory = sqlite3.Row
    row = _sample("reading_hypothesis")
    names = list(row)
    columns = ", ".join(f'"{name}"' for name in names)
    marks = ", ".join("?" for _ in names)
    connection.execute(
        f'INSERT INTO "reading_hypothesis" ({columns}) VALUES ({marks})',
        tuple(_sql_value("reading_hypothesis", name, row[name]) for name in names),
    )
    before = connection.execute('SELECT * FROM "reading_hypothesis"').fetchall()
    migrate_2_to_3(connection)
    try:
        assert user_version(connection) == 3
        assert schema_sql(connection) == expected_v3_schema_sql()
        assert "restriction_note" in application_tables(connection)
        current = connection.execute('SELECT * FROM "reading_hypothesis"').fetchall()
        assert len(current) == 1
        assert tuple(current[0]) == tuple(before[0])
        empty = connection.execute('SELECT COUNT(*) FROM "restriction_note"').fetchone()
        assert empty is not None
        assert tuple(empty) == (0,)
        connection.execute(
            'INSERT INTO "restriction_note" ("id", "note", "recorded_at") '
            "VALUES (?, ?, ?)",
            (_ROW_ID, "Museum loan. Do not circulate.", "2020-01-01T00:00:00Z"),
        )
        with pytest.raises(sqlite3.IntegrityError, match="rejects UPDATE"):
            connection.execute('UPDATE "restriction_note" SET "note" = "note"')
        with pytest.raises(sqlite3.IntegrityError, match="rejects DELETE"):
            connection.execute('DELETE FROM "restriction_note"')
        names = connection.execute(
            'SELECT "version", "name" FROM "schema_migration" ORDER BY "version"'
        ).fetchall()
        assert [tuple(row) for row in names] == [
            (1, "migrate_0_to_1"),
            (2, "migrate_1_to_2"),
            (3, "migrate_2_to_3"),
        ]
        with pytest.raises(StoreError, match="schema version 2"):
            migrate_2_to_3(connection)
    finally:
        connection.close()


def test_open_migrates_a_frozen_v2_project_and_rewrites_schema_version(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "v2"
    connection = _v2_project(root)
    connection.close()
    project = open_project(root, **_open_kwargs(home))
    try:
        assert user_version(project.connection) == 4
        assert project.verify() == ()
        stored = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
        assert stored == {"project_id": _ROW_ID, "schema_version": 4}
        assert project.current_restriction_note() is None
        first = project.append_restriction_note("First restriction.")
        second = project.append_restriction_note("Second restriction.")
        current = project.current_restriction_note()
        assert current is not None
        expected = max(
            (first, second),
            key=lambda row: (str(row["recorded_at"]), str(row["id"])),
        )
        assert current["id"] == expected["id"]
        assert current["note"] == expected["note"]
        assert first["id"] != second["id"]
        with pytest.raises(StoreError, match="empty restriction note"):
            project.append_restriction_note("")
        with pytest.raises(sqlite3.IntegrityError, match="rejects UPDATE"):
            project.connection.execute(
                'UPDATE "restriction_note" SET "note" = \'other\''
            )
        with pytest.raises(sqlite3.IntegrityError, match="rejects DELETE"):
            project.connection.execute('DELETE FROM "restriction_note"')
        assert NO_RESTRICTION_NOTE == "No restriction note is stored."
    finally:
        project.close()


def test_current_restriction_note_is_latest_recorded_at_then_id(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    project = init_project(tmp_path / "project", **_open_kwargs(home))
    try:
        assert project.current_restriction_note() is None
        older = {
            "id": "00000000-0000-4000-8000-000000000010",
            "note": "Older note.",
            "recorded_at": "2020-01-01T00:00:00Z",
        }
        same_time_low = {
            "id": "00000000-0000-4000-8000-000000000011",
            "note": "Same time, lower id.",
            "recorded_at": "2021-01-01T00:00:00Z",
        }
        same_time_high = {
            "id": "00000000-0000-4000-8000-000000000012",
            "note": "Same time, higher id.",
            "recorded_at": "2021-01-01T00:00:00Z",
        }
        project.insert("restriction_note", older)
        project.insert("restriction_note", same_time_high)
        project.insert("restriction_note", same_time_low)
        current = project.current_restriction_note()
        assert current is not None
        assert current["id"] == same_time_high["id"]
        assert current["note"] == "Same time, higher id."
        assert project.verify() == ()
    finally:
        project.close()
