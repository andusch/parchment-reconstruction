"""Schema version 4 for the project store.

Schema version 1 is the frozen DDL in ``prw.schema_v1``. Schema version 2 is
the frozen DDL in ``prw.schema_v2``. This module is the current row shape.
``migrate_1_to_2`` adds the columns and the table that version 1 does not
have: optional ``supersedes_id`` and ``text_line_id`` on readings, optional
``supersedes_id``, ``operator_id``, and ``session_id`` on assemblies, and
``working_reconstruction``. ``migrate_2_to_3`` adds the append-only
``restriction_note`` table. ``migrate_3_to_4`` widens the ``source_image``
``media_type`` vocabulary to ``image/tiff``, ``image/png``, and
``image/jpeg``. SQLite cannot alter a CHECK constraint, so that migration
rebuilds the ``source_image`` table and copies the rows unchanged.

Three columns are the id inputs the data model already describes and the
entity tables there do not list as their own rows: ``fragment.project_id``,
``coordinate_frame.origin``, and ``grapheme_hypothesis.position``.

Triggers reject UPDATE and DELETE. Hypothesis tables are the content rows
and the append-only status and decision rows. Every other evidence table
and ``schema_migration`` get the same triggers, so a stored row is not
rewritten.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

SCHEMA_VERSION = 4
RECORDS_DB = "records.sqlite"
MANIFEST_NAME = "manifest.json"
ORIGINALS_DIR = "originals"
LAYOUT_DIRECTORIES = (
    ORIGINALS_DIR,
    "observations",
    "runs",
    "validations",
    "exports",
)

Kind = Literal[
    "text",
    "uuid",
    "int",
    "real",
    "bool",
    "digest",
    "hash",
    "timestamp",
    "json",
]

_SQL_TYPE: dict[Kind, str] = {
    "text": "TEXT",
    "uuid": "TEXT",
    "int": "INTEGER",
    "real": "REAL",
    "bool": "INTEGER",
    "digest": "TEXT",
    "hash": "TEXT",
    "timestamp": "TEXT",
    "json": "TEXT",
}

_PRODUCER = ("human", "machine", "imported")
_RESTORATION_PRODUCER = ("human", "imported")
_FACE = ("recto", "verso", "unknown")
_IDENTIFICATION = ("catalogued", "detected", "confirmed")
_TEXT_STATUS = ("human_read", "unclear", "ocr_inferred")
_DECISION = ("accept", "reject", "defer")
_EVENT_STATUS = (
    "proposed",
    "rejected",
    "rejected-via-ValidationDecision",
    "contested",
    "invalidated",
)
_RUN_STATUS = ("completed", "cancelled", "failed")
_FRAME_KIND = ("source_pixels", "fragment_local_mm", "page_global_mm")
_UNIT = ("px", "mm")
_AXIS_X = ("+x right",)
_AXIS_Y = ("+y down",)
_GATE = ("physical", "language", "human")
_OUTCOME = ("admitted", "excluded")
_MEDIA = ("image/tiff", "image/png", "image/jpeg")
_LEIDEN = ("leiden",)


class StoreError(ValueError):
    """The project store refused a read or a write."""

    def __init__(self, message: str, notices: tuple[object, ...] = ()) -> None:
        super().__init__(message)
        self.notices = notices


@dataclass(frozen=True, slots=True)
class Column:
    """One stored field. An optional column is SQL NULL when the field is absent."""

    name: str
    kind: Kind
    required: bool = True
    vocabulary: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Table:
    """One entity table. ``hypothesis`` marks the ADR-0007 hypothesis tables."""

    name: str
    columns: tuple[Column, ...]
    hypothesis: bool


def _column(
    name: str,
    kind: Kind,
    *,
    required: bool = True,
    vocabulary: tuple[str, ...] = (),
) -> Column:
    return Column(name, kind, required, vocabulary)


def _table(
    name: str,
    columns: tuple[Column, ...],
    *,
    hypothesis: bool = False,
) -> Table:
    return Table(name, columns, hypothesis)


def _optional(name: str, kind: Kind) -> Column:
    return _column(name, kind, required=False)


TABLES: tuple[Table, ...] = (
    _table(
        "source_image",
        (
            _column("content_hash", "digest"),
            _column("byte_length", "int"),
            _column("media_type", "text", vocabulary=_MEDIA),
            _column("pixel_width", "int"),
            _column("pixel_height", "int"),
            _column("fragment_id", "uuid"),
            _optional("claimed_resolution_ppi", "real"),
            _column("face", "text", vocabulary=_FACE),
            _column("group_scan", "bool"),
            _column("color_space", "text"),
            _optional("color_profile_ref", "text"),
            _column("protocol_version", "text"),
            _column("storage_path", "text"),
        ),
    ),
    _table(
        "protocol_exception",
        (
            _column("source_image_id", "uuid"),
            _column("rule_id", "text"),
            _column("description", "text"),
            _column("recorded_by", "text"),
            _column("recorded_at", "timestamp"),
        ),
    ),
    _table(
        "integrity_failure",
        (
            _column("source_image_id", "uuid"),
            _column("presented_hash", "digest"),
            _column("expected_hash", "digest"),
            _column("timestamp", "timestamp"),
        ),
    ),
    _table(
        "calibration_observation",
        (
            _column("source_image_id", "uuid"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _column("epistemic_class", "text", vocabulary=("observed",)),
            _column("pixels_per_mm", "real"),
            _column("uncertainty", "real"),
            _column("evidence_description", "text"),
            _column("frame_id", "uuid"),
            _column("transform_id", "uuid"),
            _optional("provenance_id", "uuid"),
        ),
    ),
    _table(
        "calibration_transform",
        (
            _column("source_image_id", "uuid"),
            _column("from_frame_id", "uuid"),
            _column("to_frame_id", "uuid"),
            _column("rotation_radians", "real"),
            _column("translation_x", "real"),
            _column("translation_y", "real"),
            _column("uniform_scale", "real"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _column("epistemic_class", "text", vocabulary=("observed",)),
        ),
    ),
    _table(
        "diagnostic_record",
        (
            _column("source_image_id", "uuid"),
            _column("coefficients", "json"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _optional("run_id", "uuid"),
            _optional("operator_id", "text"),
            _optional("session_id", "text"),
            _column("epistemic_class", "text", vocabulary=("interpretation",)),
            _optional("provenance_id", "uuid"),
        ),
        hypothesis=True,
    ),
    _table(
        "coordinate_frame",
        (
            _column("kind", "text", vocabulary=_FRAME_KIND),
            _column("origin_description", "text"),
            _column("axis_x_direction", "text", vocabulary=_AXIS_X),
            _column("axis_y_direction", "text", vocabulary=_AXIS_Y),
            _column("unit", "text", vocabulary=_UNIT),
            _column("owner_id", "uuid"),
            _optional("establishing_outline_revision_id", "uuid"),
            _column("origin", "json"),
        ),
    ),
    _table(
        "page_frame",
        (
            _column("frame_id", "uuid"),
            _column("min_width_mm", "real"),
            _column("max_width_mm", "real"),
            _column("min_height_mm", "real"),
            _column("max_height_mm", "real"),
        ),
    ),
    _table(
        "rigid_transform",
        (
            _column("from_frame_id", "uuid"),
            _column("to_frame_id", "uuid"),
            _column("rotation_radians", "real"),
            _column("translation_x", "real"),
            _column("translation_y", "real"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _column("epistemic_class", "text", vocabulary=("hypothesis",)),
            _optional("provenance_id", "uuid"),
        ),
        hypothesis=True,
    ),
    _table(
        "fragment",
        (
            _column("project_id", "uuid"),
            _column("label", "text"),
            _column("identification_status", "text", vocabulary=_IDENTIFICATION),
        ),
    ),
    _table(
        "fragment_extent",
        (
            _column("fragment_id", "uuid"),
            _column("source_image_id", "uuid"),
            _column("frame_id", "uuid"),
            _column("geometry", "json"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _column("epistemic_class", "text", vocabulary=("observed",)),
            _optional("provenance_id", "uuid"),
        ),
    ),
    _table(
        "fragment_outline_revision",
        (
            _column("fragment_id", "uuid"),
            _column("frame_id", "uuid"),
            _column("polygon", "json"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _optional("run_id", "uuid"),
            _optional("operator_id", "text"),
            _optional("session_id", "text"),
            _column("epistemic_class", "text", vocabulary=("interpretation",)),
            _optional("provenance_id", "uuid"),
            _optional("supersedes_id", "uuid"),
        ),
        hypothesis=True,
    ),
    _table(
        "edge_arc",
        (
            _column("outline_revision_id", "uuid"),
            _column("frame_id", "uuid"),
            _column("geometry", "json"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _optional("run_id", "uuid"),
            _optional("operator_id", "text"),
            _optional("session_id", "text"),
            _column("epistemic_class", "text", vocabulary=("interpretation",)),
            _optional("provenance_id", "uuid"),
        ),
        hypothesis=True,
    ),
    _table(
        "join_hypothesis",
        (
            _optional("run_id", "uuid"),
            _column("fragment_a_id", "uuid"),
            _column("edge_a_id", "uuid"),
            _column("fragment_b_id", "uuid"),
            _column("edge_b_id", "uuid"),
            _column("transform_id", "uuid"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _column("scores", "json"),
            _optional("provenance_id", "uuid"),
        ),
        hypothesis=True,
    ),
    _table(
        "assembly_hypothesis",
        (
            _optional("run_id", "uuid"),
            _column("page_frame_id", "uuid"),
            _column("join_ids", "json"),
            _column("placements", "json"),
            _column("unplaced_fragment_ids", "json"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _column("scores", "json"),
            _optional("provenance_id", "uuid"),
            _optional("supersedes_id", "uuid"),
            _optional("operator_id", "text"),
            _optional("session_id", "text"),
        ),
        hypothesis=True,
    ),
    _table(
        "gap_region",
        (
            _optional("run_id", "uuid"),
            _column("assembly_id", "uuid"),
            _column("geometry", "json"),
            _column("extent", "json"),
            _column("uncertainty", "real"),
            _column("frame_id", "uuid"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _column("epistemic_class", "text", vocabulary=("hypothesis",)),
        ),
        hypothesis=True,
    ),
    _table(
        "text_line_hypothesis",
        (
            _optional("run_id", "uuid"),
            _optional("operator_id", "text"),
            _optional("session_id", "text"),
            _column("fragment_id", "uuid"),
            _column("outline_revision_id", "uuid"),
            _column("frame_id", "uuid"),
            _column("baseline", "json"),
            _column("region", "json"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _column("epistemic_class", "text", vocabulary=("interpretation",)),
            _optional("provenance_id", "uuid"),
        ),
        hypothesis=True,
    ),
    _table(
        "text_line_order",
        (
            _column("fragment_id", "uuid"),
            _column("order_alternatives", "json"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _optional("run_id", "uuid"),
            _optional("operator_id", "text"),
            _optional("session_id", "text"),
            _column("epistemic_class", "text", vocabulary=("interpretation",)),
            _optional("provenance_id", "uuid"),
        ),
        hypothesis=True,
    ),
    _table(
        "reading_hypothesis",
        (
            _optional("run_id", "uuid"),
            _optional("operator_id", "text"),
            _optional("session_id", "text"),
            _column("anchor_id", "uuid"),
            _column("grapheme_ids", "json"),
            _column("script", "text"),
            _column("language", "text"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _column("epistemic_class", "text", vocabulary=("interpretation",)),
            _optional("scores", "json"),
            _optional("provenance_id", "uuid"),
            _optional("supersedes_id", "uuid"),
            _optional("text_line_id", "uuid"),
        ),
        hypothesis=True,
    ),
    _table(
        "grapheme_hypothesis",
        (
            _column("reading_id", "uuid"),
            _column("text", "text"),
            _column("text_status", "text", vocabulary=_TEXT_STATUS),
            _column("epistemic_class", "text", vocabulary=("interpretation",)),
            _column("ink_region_frame_id", "uuid"),
            _column("ink_region", "json"),
            _column("producer", "text", vocabulary=_PRODUCER),
            _optional("run_id", "uuid"),
            _optional("operator_id", "text"),
            _optional("session_id", "text"),
            _column("position", "int"),
        ),
        hypothesis=True,
    ),
    _table(
        "validation_decision",
        (
            _column("target_hypothesis_id", "uuid"),
            _column("actor", "text"),
            _column("decided_at", "timestamp"),
            _column("decision", "text", vocabulary=_DECISION),
            _optional("comment", "text"),
        ),
        hypothesis=True,
    ),
    _table(
        "status_event",
        (
            _column("target_id", "uuid"),
            _column("status", "text", vocabulary=_EVENT_STATUS),
            _column("recorded_at", "timestamp"),
            _column("actor", "text"),
        ),
        hypothesis=True,
    ),
    _table(
        "scholarly_restoration",
        (
            _column("supplied_content", "text"),
            _column("editorial_convention", "text", vocabulary=_LEIDEN),
            _column("gap_region_ids", "json"),
            _column("grapheme_ids", "json"),
            _column("cited_hypothesis_ids", "json"),
            _column("producer", "text", vocabulary=_RESTORATION_PRODUCER),
            _column("epistemic_class", "text", vocabulary=("hypothesis",)),
            _column("actor", "text"),
            _column("created_at", "timestamp"),
        ),
        hypothesis=True,
    ),
    _table(
        "working_reconstruction",
        (
            _column("name", "text"),
            _column("assembly_id", "uuid"),
            _optional("chosen_reading_ids", "json"),
            _column("producer", "text", vocabulary=("human",)),
            _column("operator_id", "text"),
            _column("session_id", "text"),
            _column("epistemic_class", "text", vocabulary=("hypothesis",)),
            _optional("supersedes_id", "uuid"),
            _column("created_at", "timestamp"),
        ),
        hypothesis=True,
    ),
    _table(
        "restriction_note",
        (
            _column("note", "text"),
            _column("recorded_at", "timestamp"),
        ),
    ),
    _table(
        "screening_event",
        (
            _column("hypothesis_id", "uuid"),
            _column("gate", "text", vocabulary=_GATE),
            _column("outcome", "text", vocabulary=_OUTCOME),
            _column("run_id", "uuid"),
        ),
    ),
    _table(
        "provenance_envelope",
        (
            _column("source_hashes", "json"),
            _column("parameter_blob", "text"),
            _column("parameter_hash", "digest"),
            _column("algorithm_name", "text"),
            _column("algorithm_version", "text"),
            _column("model_hash", "hash"),
            _optional("random_seed", "int"),
            _column("code_version", "text"),
            _column("decoder_name", "text"),
            _column("decoder_version", "text"),
        ),
    ),
    _table(
        "algorithm_run",
        (
            _optional("attempt_id", "uuid"),
            _column("provenance_id", "uuid"),
            _column("join_ids", "json"),
            _column("assembly_ids", "json"),
            _column("reading_ids", "json"),
            _column("line_ids", "json"),
            _column("line_order_ids", "json"),
            _column("status", "text", vocabulary=_RUN_STATUS),
            _column("started_at", "timestamp"),
        ),
    ),
)

TABLES_BY_NAME: dict[str, Table] = {table.name: table for table in TABLES}
HYPOTHESIS_TABLES: tuple[str, ...] = tuple(
    table.name for table in TABLES if table.hypothesis
)
ENTITY_TABLES: tuple[str, ...] = tuple(table.name for table in TABLES)

_ORIGIN_FOR_KIND = {
    "source_pixels": "Top-left pixel",
    "fragment_local_mm": "first-outline centroid",
    "page_global_mm": "minimum page corner",
}


def quote_identifier(name: str) -> str:
    """Return a double-quoted SQLite identifier."""
    if not name.replace("_", "").isalnum():
        raise StoreError(f"{name} is not a store identifier.")
    return f'"{name}"'


def create_table_sql(table: Table) -> str:
    """Return the CREATE TABLE statement for ``table``, including ``id``."""
    lines = [f"  {quote_identifier('id')} TEXT PRIMARY KEY"]
    for column in table.columns:
        null = " NOT NULL" if column.required else ""
        check = _check_sql(column)
        lines.append(
            f"  {quote_identifier(column.name)} {_SQL_TYPE[column.kind]}{null}{check}"
        )
    body = ",\n".join(lines)
    return f"CREATE TABLE {quote_identifier(table.name)} (\n{body}\n)"


def _check_sql(column: Column) -> str:
    quoted = quote_identifier(column.name)
    if column.kind == "bool":
        return f" CHECK ({quoted} IN (0, 1))"
    if not column.vocabulary:
        return ""
    values = ", ".join(
        "'" + item.replace("'", "''") + "'" for item in column.vocabulary
    )
    return f" CHECK ({quoted} IN ({values}))"


def trigger_sql(name: str, operation: str) -> str:
    """Return a trigger that rejects ``operation`` on ``name``."""
    if operation not in {"UPDATE", "DELETE"}:
        raise StoreError("A store trigger rejects UPDATE or DELETE.")
    verb = operation.lower()
    message = f"{name} rejects {operation}"
    return (
        f"CREATE TRIGGER {quote_identifier(f'{name}_reject_{verb}')} "
        f"BEFORE {operation} ON {quote_identifier(name)} "
        f"BEGIN SELECT RAISE(ABORT, '{message}'); END"
    )


def _migration_table_sql() -> str:
    version = quote_identifier("version")
    name = quote_identifier("name")
    return (
        f"CREATE TABLE {quote_identifier('schema_migration')} (\n"
        f"  {version} INTEGER PRIMARY KEY,\n"
        f"  {name} TEXT NOT NULL\n"
        ")"
    )


def statements() -> tuple[str, ...]:
    """Return logical CREATE statements for schema version 4.

    ``migrate_0_to_1`` executes the frozen version 1 text. ``migrate_1_to_2``
    appends columns, so ``sqlite_master`` for those two tables is not this
    text. Column names still match ``TABLES``. ``migrate_2_to_3`` adds
    ``restriction_note``. ``migrate_3_to_4`` rebuilds ``source_image`` with
    the wider ``media_type`` vocabulary, so its ``sqlite_master`` text is
    not the frozen version 1 text either.
    """
    created = [_migration_table_sql()]
    created.extend(create_table_sql(table) for table in TABLES)
    triggers: list[str] = []
    for name in ("schema_migration", *ENTITY_TABLES):
        triggers.append(trigger_sql(name, "UPDATE"))
        triggers.append(trigger_sql(name, "DELETE"))
    return tuple([*created, *triggers])


def origin_description_for(kind: str) -> str:
    """Return the ADR-0011 origin description stored for ``kind``."""
    try:
        return _ORIGIN_FOR_KIND[kind]
    except KeyError as exc:
        raise StoreError(
            "Frame kind is source_pixels, fragment_local_mm, or page_global_mm."
        ) from exc
