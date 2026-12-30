"""Migrations for the project database.

Schema version 0 is an empty SQLite file: ``user_version`` is 0 and there
are no application tables. ``migrate_0_to_1`` builds schema version 1 from
the frozen DDL. ``migrate_1_to_2`` adds the version 2 columns and the
working-reconstruction table. ``migrate_2_to_3`` adds the append-only
restriction-note table. ``migrate_3_to_4`` rebuilds the ``source_image``
table with the wider media-type vocabulary, because SQLite cannot alter a
CHECK constraint; the rows are copied unchanged. This module does not open
a project directory and does not import Qt.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace

from prw.schema import (
    SCHEMA_VERSION,
    TABLES_BY_NAME,
    StoreError,
    create_table_sql,
    trigger_sql,
)
from prw.schema_v1 import V1_STATEMENTS
from prw.schema_v2 import V2_STATEMENTS

SCHEMA_V1 = 1
SCHEMA_V2 = 2
SCHEMA_V3 = 3

_V2_COLUMNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("reading_hypothesis", ("supersedes_id", "text_line_id")),
    ("assembly_hypothesis", ("supersedes_id", "operator_id", "session_id")),
)


def user_version(connection: sqlite3.Connection) -> int:
    """Return the SQLite ``user_version`` of ``connection``."""
    row = connection.execute("PRAGMA user_version").fetchone()
    if row is None:
        raise StoreError("SQLite did not report user_version.")
    value = row[0]
    if isinstance(value, bool) or not isinstance(value, int):
        raise StoreError("SQLite user_version is an integer.")
    return value


def application_tables(connection: sqlite3.Connection) -> tuple[str, ...]:
    """Return application table names. SQLite internal tables are omitted."""
    rows = connection.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name"
    ).fetchall()
    return tuple(str(row[0]) for row in rows)


def schema_sql(connection: sqlite3.Connection) -> tuple[str, ...]:
    """Return the stored CREATE statements, sorted."""
    rows = connection.execute(
        "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY sql"
    ).fetchall()
    return tuple(str(row[0]) for row in rows)


def expected_v1_schema_sql() -> tuple[str, ...]:
    """Return the CREATE statements schema version 1 stores, sorted."""
    return tuple(sorted(V1_STATEMENTS))


def expected_v2_schema_sql() -> tuple[str, ...]:
    """Return the CREATE statements schema version 2 stores, sorted."""
    return tuple(sorted(V2_STATEMENTS))


def v2_ddl() -> tuple[str, ...]:
    """Return the statements ``migrate_1_to_2`` executes, in order."""
    alters = [
        f'ALTER TABLE "{table}" ADD COLUMN "{column}" TEXT'
        for table, columns in _V2_COLUMNS
        for column in columns
    ]
    working = TABLES_BY_NAME["working_reconstruction"]
    return tuple(
        [
            *alters,
            create_table_sql(working),
            trigger_sql(working.name, "UPDATE"),
            trigger_sql(working.name, "DELETE"),
        ]
    )


def v3_ddl() -> tuple[str, ...]:
    """Return the statements ``migrate_2_to_3`` executes, in order."""
    note = TABLES_BY_NAME["restriction_note"]
    return (
        create_table_sql(note),
        trigger_sql(note.name, "UPDATE"),
        trigger_sql(note.name, "DELETE"),
    )


def v4_ddl() -> tuple[str, ...]:
    """Return the statements ``migrate_3_to_4`` executes, in order.

    SQLite cannot alter a CHECK constraint, so ``source_image`` is rebuilt:
    a copy table with the version 4 ``media_type`` vocabulary is created,
    the rows are copied unchanged through an explicit column list, the old
    table is dropped, and the copy is renamed. Dropping the old table drops
    its reject triggers, so they are recreated on the renamed table.
    """
    source = TABLES_BY_NAME["source_image"]
    copy = replace(source, name="_source_image_v4_copy")
    columns = ", ".join(
        f'"{name}"' for name in ("id", *(column.name for column in source.columns))
    )
    return (
        create_table_sql(copy),
        f'INSERT INTO "{copy.name}" ({columns}) SELECT {columns} FROM "source_image"',
        'DROP TABLE "source_image"',
        f'ALTER TABLE "{copy.name}" RENAME TO "source_image"',
        trigger_sql(source.name, "UPDATE"),
        trigger_sql(source.name, "DELETE"),
    )


def expected_v3_schema_sql() -> tuple[str, ...]:
    """Return the CREATE statements schema version 3 stores, sorted.

    Added columns are appended by SQLite, so this is the text ``sqlite_master``
    holds after the frozen version 2 DDL and ``v3_ddl``.
    """
    connection = sqlite3.connect(":memory:")
    try:
        for statement in V2_STATEMENTS:
            connection.execute(statement)
        for statement in v3_ddl():
            connection.execute(statement)
        return schema_sql(connection)
    finally:
        connection.close()


def expected_schema_sql() -> tuple[str, ...]:
    """Return the CREATE statements schema version 4 stores, sorted.

    This is the text ``sqlite_master`` holds after the frozen version 2 DDL,
    ``v3_ddl``, and the ``source_image`` rebuild in ``v4_ddl``.
    """
    connection = sqlite3.connect(":memory:")
    try:
        for statement in V2_STATEMENTS:
            connection.execute(statement)
        for statement in v3_ddl():
            connection.execute(statement)
        for statement in v4_ddl():
            connection.execute(statement)
        return schema_sql(connection)
    finally:
        connection.close()


def migrate_0_to_1(connection: sqlite3.Connection) -> None:
    """Create schema version 1 on an empty version-0 database.

    The database is left unchanged when it is not that empty version.
    """
    if user_version(connection) != 0:
        raise StoreError("migrate_0_to_1 starts from schema version 0.")
    if application_tables(connection):
        raise StoreError("Schema version 0 has no tables.")
    connection.execute("BEGIN IMMEDIATE")
    try:
        for statement in V1_STATEMENTS:
            connection.execute(statement)
        connection.execute(
            'INSERT INTO "schema_migration" ("version", "name") VALUES (1, ?)',
            ("migrate_0_to_1",),
        )
        connection.execute(f"PRAGMA user_version = {SCHEMA_V1}")
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    if user_version(connection) != SCHEMA_V1:
        raise StoreError("migrate_0_to_1 did not record schema version 1.")
    if schema_sql(connection) != expected_v1_schema_sql():
        raise StoreError("migrate_0_to_1 did not write schema version 1.")


def migrate_1_to_2(connection: sqlite3.Connection) -> None:
    """Add schema version 2 on a frozen schema version 1 database.

    The database is left unchanged when it is not that version. Existing
    rows stay. The new columns are absent on those rows.
    """
    if user_version(connection) != SCHEMA_V1:
        raise StoreError("migrate_1_to_2 starts from schema version 1.")
    if schema_sql(connection) != expected_v1_schema_sql():
        raise StoreError("migrate_1_to_2 starts from the frozen schema version 1.")
    connection.execute("BEGIN IMMEDIATE")
    try:
        for statement in v2_ddl():
            connection.execute(statement)
        connection.execute(
            'INSERT INTO "schema_migration" ("version", "name") VALUES (2, ?)',
            ("migrate_1_to_2",),
        )
        connection.execute(f"PRAGMA user_version = {SCHEMA_V2}")
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    if user_version(connection) != SCHEMA_V2:
        raise StoreError("migrate_1_to_2 did not record schema version 2.")
    if schema_sql(connection) != expected_v2_schema_sql():
        raise StoreError("migrate_1_to_2 did not write schema version 2.")


def migrate_2_to_3(connection: sqlite3.Connection) -> None:
    """Add schema version 3 on a frozen schema version 2 database.

    The database is left unchanged when it is not that version. Existing
    rows stay. The new table starts empty.
    """
    if user_version(connection) != SCHEMA_V2:
        raise StoreError("migrate_2_to_3 starts from schema version 2.")
    if schema_sql(connection) != expected_v2_schema_sql():
        raise StoreError("migrate_2_to_3 starts from the frozen schema version 2.")
    connection.execute("BEGIN IMMEDIATE")
    try:
        for statement in v3_ddl():
            connection.execute(statement)
        connection.execute(
            'INSERT INTO "schema_migration" ("version", "name") VALUES (3, ?)',
            ("migrate_2_to_3",),
        )
        connection.execute(f"PRAGMA user_version = {SCHEMA_V3}")
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    if user_version(connection) != SCHEMA_V3:
        raise StoreError("migrate_2_to_3 did not record schema version 3.")
    if schema_sql(connection) != expected_v3_schema_sql():
        raise StoreError("migrate_2_to_3 did not write schema version 3.")


def migrate_3_to_4(connection: sqlite3.Connection) -> None:
    """Add schema version 4 on a frozen schema version 3 database.

    The database is left unchanged when it is not that version. Existing
    rows stay. SQLite cannot alter a CHECK constraint, so ``source_image``
    is rebuilt and its rows are copied unchanged.
    """
    if user_version(connection) != SCHEMA_V3:
        raise StoreError("migrate_3_to_4 starts from schema version 3.")
    if schema_sql(connection) != expected_v3_schema_sql():
        raise StoreError("migrate_3_to_4 starts from the frozen schema version 3.")
    connection.execute("BEGIN IMMEDIATE")
    try:
        for statement in v4_ddl():
            connection.execute(statement)
        connection.execute(
            'INSERT INTO "schema_migration" ("version", "name") VALUES (4, ?)',
            ("migrate_3_to_4",),
        )
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    if user_version(connection) != SCHEMA_VERSION:
        raise StoreError("migrate_3_to_4 did not record schema version 4.")
    if schema_sql(connection) != expected_schema_sql():
        raise StoreError("migrate_3_to_4 did not write schema version 4.")


def migrate(connection: sqlite3.Connection) -> int:
    """Apply every migration the database still needs, and return the version."""
    version = user_version(connection)
    if version == SCHEMA_VERSION:
        return version
    if version == 0:
        migrate_0_to_1(connection)
        version = SCHEMA_V1
    if version == SCHEMA_V1:
        migrate_1_to_2(connection)
        version = SCHEMA_V2
    if version == SCHEMA_V2:
        migrate_2_to_3(connection)
        version = SCHEMA_V3
    if version == SCHEMA_V3:
        migrate_3_to_4(connection)
        version = user_version(connection)
    if version != SCHEMA_VERSION:
        raise StoreError(f"Schema version {version} has no migration.")
    return version
