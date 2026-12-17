# ADR 0020: Schema version 2

- Status: Accepted
- Date: 2026-12-17

## Context

[ADR 0007](0007-project-persistence.md) stores the project in SQLite through the standard-library `sqlite3` module. Schema version 1 is every entity [DATA_MODEL.md](../DATA_MODEL.md) already described, created by `migrate_0_to_1` from an empty database. [ADR 0006](0006-append-only-hypotheses.md) requires a revision to be a new row with `supersedes_id`. [ADR 0013](0013-human-outline-correction.md) uses that link for a human outline. [ADR 0017](0017-canvas-placement-revisions.md) says a canvas move is a new placement revision and does not add a project-format field. The version 1 assembly row has no `supersedes_id`, `operator_id`, or `session_id`. The version 1 reading row has no `supersedes_id` and no `text_line_id`. Nothing in version 1 stores a named working reconstruction. Andu accepted those three additions on 2026-12-16. They land in one migration, not one migration per addition.

## Decision

Schema version 2 is `migrate_1_to_2` applied to the frozen schema version 1 DDL.

- A reading gains optional `supersedes_id` and optional `text_line_id`. `supersedes_id` cites the reading a human correction replaces. That correction has `producer: human` and no run. `text_line_id` cites the line a reading reads. Either field may be absent. An absent field is omitted from the content id. It is not stored as null in that id. A version 1 reading keeps its id.
- An assembly gains optional `supersedes_id`, `operator_id`, and `session_id`. A human revision sets all three, has `producer: human`, and has no run. The earlier assembly stays. There is no operator name field. An absent field is omitted from the content id. A version 1 assembly keeps its id.
- `WorkingReconstruction` is a new hypothesis table. The row stores `name`, one `assembly_id`, optional `chosen_reading_ids`, `producer: human`, `operator_id`, `session_id`, `epistemic_class: hypothesis`, optional `supersedes_id`, and `created_at`. The id is a UUIDv5 of that content. `created_at` is not an input. An omitted `chosen_reading_ids` or `supersedes_id` is absent from the content. A rename is a new row. The earlier row stays. An interface that names the row says `Working reconstruction (hypothesis): NAME`.
- Append-only storage stays triggers that reject UPDATE and DELETE. `working_reconstruction` gets the same triggers. Existing rows are not rewritten. Their new columns are absent.
- A new project runs `migrate_0_to_1` and then `migrate_1_to_2`. `manifest.json` records `schema_version: 2`. Opening a schema version 1 project runs `migrate_1_to_2` and rewrites `schema_version` to `2`.

This record does not draw a canvas, does not add a readings command, and does not add a dock. It does not decide whether a working reconstruction may cite a contested assembly.

## Consequences

- [ADR 0006](0006-append-only-hypotheses.md), [ADR 0007](0007-project-persistence.md), [ADR 0013](0013-human-outline-correction.md), and [ADR 0017](0017-canvas-placement-revisions.md) stay Accepted. None is superseded.
- Schema version 1 remains the frozen DDL `migrate_0_to_1` executes. Later columns are not edited into that text.
- No new runtime dependency is added. The migration uses `sqlite3` from the Python standard library.
- Ranked joins, and accept, reject, and defer, keep their current behaviour. Every join is a hypothesis. Rank 1 is not a mate.

## Related

- [ADR 0006](0006-append-only-hypotheses.md)
- [ADR 0007](0007-project-persistence.md)
- [ADR 0013](0013-human-outline-correction.md)
- [ADR 0017](0017-canvas-placement-revisions.md)
- [DATA_MODEL.md](../DATA_MODEL.md#workingreconstruction)
