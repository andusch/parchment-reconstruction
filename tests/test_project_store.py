"""Schema version 1: an empty version 0, a built version 1, and append-only rows."""

import hashlib
import sqlite3
import uuid
from pathlib import Path

import pytest

from prw.identity import hash_value
from prw.migrate import (
    application_tables,
    expected_schema_sql,
    migrate,
    migrate_0_to_1,
    schema_sql,
    user_version,
)
from prw.schema import (
    ENTITY_TABLES,
    HYPOTHESIS_TABLES,
    LAYOUT_DIRECTORIES,
    SCHEMA_VERSION,
    TABLES_BY_NAME,
    Column,
    StoreError,
)
from prw.store import init_project, open_project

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


def test_schema_version_1_has_the_data_model_tables_and_not_version_2() -> None:
    assert SCHEMA_VERSION == 1
    assert len(ENTITY_TABLES) == 26
    assert "working_reconstruction" not in ENTITY_TABLES
    reading = {column.name for column in TABLES_BY_NAME["reading_hypothesis"].columns}
    assembly = {column.name for column in TABLES_BY_NAME["assembly_hypothesis"].columns}
    outline = {
        column.name for column in TABLES_BY_NAME["fragment_outline_revision"].columns
    }
    assert "supersedes_id" not in reading
    assert "text_line_id" not in reading
    assert "operator_id" not in assembly
    assert "session_id" not in assembly
    assert "supersedes_id" not in assembly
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
        assert user_version(built.connection) == 1
        assert schema_sql(connection) == expected_schema_sql()
        assert schema_sql(built.connection) == schema_sql(connection)
        assert application_tables(connection) == application_tables(built.connection)
        migrated = connection.execute(
            'SELECT "version", "name" FROM "schema_migration"'
        ).fetchall()
        built_rows = built.connection.execute(
            'SELECT "version", "name" FROM "schema_migration"'
        ).fetchall()
        assert [tuple(row) for row in migrated] == [(1, "migrate_0_to_1")]
        assert [tuple(row) for row in built_rows] == [(1, "migrate_0_to_1")]
        assert migrate(built.connection) == 1
        count = built.connection.execute(
            'SELECT COUNT(*) FROM "schema_migration"'
        ).fetchone()
        assert count is not None
        assert tuple(count) == (1,)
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
        reading["supersedes_id"] = _ROW_ID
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
