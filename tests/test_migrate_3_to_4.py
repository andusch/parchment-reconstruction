"""Schema version 4: the source_image rebuild migration and its guards."""

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from prw.identity import canonical_json_bytes
from prw.migrate import (
    expected_v3_schema_sql,
    migrate_0_to_1,
    migrate_1_to_2,
    migrate_2_to_3,
    migrate_3_to_4,
    schema_sql,
    user_version,
)
from prw.schema import LAYOUT_DIRECTORIES, MANIFEST_NAME, RECORDS_DB, StoreError
from prw.store import open_project

_HOME_ENV: dict[str, str] = {}
_ROW_ID = "00000000-0000-4000-8000-000000000001"
_SOURCE_ROW_ID = "00000000-0000-4000-8000-000000000021"
_PNG_ROW_ID = "00000000-0000-4000-8000-000000000022"
_FRAGMENT_ID = "00000000-0000-4000-8000-000000000023"

_SOURCE_COLUMNS = (
    '"id", "content_hash", "byte_length", "media_type", "pixel_width", '
    '"pixel_height", "fragment_id", "claimed_resolution_ppi", "face", '
    '"group_scan", "color_space", "color_profile_ref", "protocol_version", '
    '"storage_path"'
)


def _open_kwargs(home: Path) -> dict[str, object]:
    return {"home": home, "env": _HOME_ENV, "platform": "linux"}


def _source_row(row_id: str, data: bytes, media_type: str) -> tuple[object, ...]:
    digest = hashlib.sha256(data).hexdigest()
    return (
        row_id,
        f"sha256:{digest}",
        len(data),
        media_type,
        8,
        8,
        _FRAGMENT_ID,
        None,
        "unknown",
        0,
        "gray",
        None,
        "synthetic",
        f"originals/{digest}",
    )


def _insert_source(connection: sqlite3.Connection, row: tuple[object, ...]) -> None:
    marks = ", ".join("?" for _ in row)
    connection.execute(
        f'INSERT INTO "source_image" ({_SOURCE_COLUMNS}) VALUES ({marks})', row
    )


def _v3_project(root: Path) -> sqlite3.Connection:
    """Build a schema version 3 directory the way production did, not from init."""
    root.mkdir()
    for name in LAYOUT_DIRECTORIES:
        (root / name).mkdir()
    manifest = {"project_id": _ROW_ID, "schema_version": 3}
    (root / MANIFEST_NAME).write_bytes(canonical_json_bytes(manifest) + b"\n")
    connection = sqlite3.connect(root / RECORDS_DB, isolation_level=None)
    migrate_0_to_1(connection)
    migrate_1_to_2(connection)
    migrate_2_to_3(connection)
    return connection


def test_open_migrates_a_v3_project_and_accepts_png_rows(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "v3"
    connection = _v3_project(root)
    tiff_bytes = b"II*\x00 synthetic tiff bytes"
    _insert_source(connection, _source_row(_SOURCE_ROW_ID, tiff_bytes, "image/tiff"))
    tiff_digest = hashlib.sha256(tiff_bytes).hexdigest()
    (root / "originals" / tiff_digest).write_bytes(tiff_bytes)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        _insert_source(
            connection,
            _source_row(_PNG_ROW_ID, b"\x89PNG\r\n\x1a\n synthetic", "image/png"),
        )
    before = connection.execute('SELECT * FROM "source_image"').fetchall()
    assert user_version(connection) == 3
    assert schema_sql(connection) == expected_v3_schema_sql()
    connection.close()

    project = open_project(root, **_open_kwargs(home))
    try:
        assert user_version(project.connection) == 4
        stored = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
        assert stored == {"project_id": _ROW_ID, "schema_version": 4}
        after = project.connection.execute('SELECT * FROM "source_image"').fetchall()
        assert [tuple(row) for row in after] == [tuple(row) for row in before]
        fetched = project.fetch("source_image", _SOURCE_ROW_ID)
        assert fetched is not None
        assert fetched["media_type"] == "image/tiff"
        assert project.verify() == ()
        names = project.connection.execute(
            'SELECT "version", "name" FROM "schema_migration" ORDER BY "version"'
        ).fetchall()
        assert [tuple(row) for row in names] == [
            (1, "migrate_0_to_1"),
            (2, "migrate_1_to_2"),
            (3, "migrate_2_to_3"),
            (4, "migrate_3_to_4"),
        ]
        png_bytes = b"\x89PNG\r\n\x1a\n synthetic png bytes"
        project.store_original(png_bytes)
        png_digest = hashlib.sha256(png_bytes).hexdigest()
        project.insert(
            "source_image",
            {
                "id": _PNG_ROW_ID,
                "content_hash": f"sha256:{png_digest}",
                "byte_length": len(png_bytes),
                "media_type": "image/png",
                "pixel_width": 8,
                "pixel_height": 8,
                "fragment_id": _FRAGMENT_ID,
                "face": "unknown",
                "group_scan": False,
                "color_space": "gray",
                "protocol_version": "synthetic",
                "storage_path": f"originals/{png_digest}",
            },
        )
        inserted = project.fetch("source_image", _PNG_ROW_ID)
        assert inserted is not None
        assert inserted["media_type"] == "image/png"
        assert project.verify() == ()
        with pytest.raises(sqlite3.IntegrityError, match="rejects UPDATE"):
            project.connection.execute('UPDATE "source_image" SET "id" = "id"')
        with pytest.raises(sqlite3.IntegrityError, match="rejects DELETE"):
            project.connection.execute('DELETE FROM "source_image"')
    finally:
        project.close()


def test_migrate_3_to_4_refuses_a_version_2_database(tmp_path: Path) -> None:
    connection = sqlite3.connect(tmp_path / "v2.sqlite", isolation_level=None)
    try:
        migrate_0_to_1(connection)
        migrate_1_to_2(connection)
        assert user_version(connection) == 2
        before_sql = schema_sql(connection)
        with pytest.raises(StoreError, match="starts from schema version 3"):
            migrate_3_to_4(connection)
        assert user_version(connection) == 2
        assert schema_sql(connection) == before_sql
        migrations = connection.execute(
            'SELECT "version" FROM "schema_migration" ORDER BY "version"'
        ).fetchall()
        assert [tuple(row) for row in migrations] == [(1,), (2,)]
    finally:
        connection.close()


def test_migrate_3_to_4_refuses_a_non_frozen_v3_schema_text(tmp_path: Path) -> None:
    connection = sqlite3.connect(tmp_path / "tampered.sqlite", isolation_level=None)
    try:
        migrate_0_to_1(connection)
        migrate_1_to_2(connection)
        migrate_2_to_3(connection)
        connection.execute('CREATE TABLE "unexpected" ("id" TEXT PRIMARY KEY)')
        assert user_version(connection) == 3
        before_sql = schema_sql(connection)
        assert before_sql != expected_v3_schema_sql()
        with pytest.raises(StoreError, match="frozen schema version 3"):
            migrate_3_to_4(connection)
        assert user_version(connection) == 3
        assert schema_sql(connection) == before_sql
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
        assert ("unexpected",) in [tuple(row) for row in tables]
        migrations = connection.execute(
            'SELECT "version" FROM "schema_migration" ORDER BY "version"'
        ).fetchall()
        assert [tuple(row) for row in migrations] == [(1,), (2,), (3,)]
    finally:
        connection.close()
