"""Migrations for the project database.

Schema version 0 is an empty SQLite file: ``user_version`` is 0 and there
are no application tables. ``migrate_0_to_1`` builds schema version 1 on
that file. A later version is a new function. This module does not open a
project directory and does not import Qt.
"""

from __future__ import annotations

import sqlite3

from prw.schema import SCHEMA_VERSION, StoreError, statements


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


def expected_schema_sql() -> tuple[str, ...]:
    """Return the CREATE statements schema version 1 writes, sorted."""
    return tuple(sorted(statements()))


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
        for statement in statements():
            connection.execute(statement)
        connection.execute(
            'INSERT INTO "schema_migration" ("version", "name") VALUES (1, ?)',
            ("migrate_0_to_1",),
        )
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.execute("COMMIT")
    except Exception:
        connection.execute("ROLLBACK")
        raise
    if user_version(connection) != SCHEMA_VERSION:
        raise StoreError("migrate_0_to_1 did not record schema version 1.")
    if schema_sql(connection) != expected_schema_sql():
        raise StoreError("migrate_0_to_1 did not write schema version 1.")


def migrate(connection: sqlite3.Connection) -> int:
    """Apply every migration the database still needs, and return the version."""
    version = user_version(connection)
    if version == SCHEMA_VERSION:
        return version
    if version != 0:
        raise StoreError(f"Schema version {version} has no migration.")
    migrate_0_to_1(connection)
    return user_version(connection)
