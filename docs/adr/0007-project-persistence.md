# ADR 0007: Project persistence

- Status: Accepted
- Date: 2026-10-07

## Context

Ingest, hypotheses, decisions, and exports have to live in a project directory the operator controls. The directory layout is the project format. [Q-ENG-01](../ARCHITECTURE.md#q-eng-01) is open. A stored project writes `schema_version: 1` in `manifest.json`. After ingest, the `originals/` copy is the authoritative byte source.

## Options

1. A directory of content-addressed files plus JSON records.
2. A single SQLite database, with original images stored as files beside it.
3. SQLite for records and content-addressed files for originals. The architecture sketches this layout: `manifest.json`, `originals/`, `observations/`, `runs/`, `validations/`, and `exports/`.

Paths must not encode a join, a page, or a reading. Scientific conclusions belong in records.

## Decision

Not accepted. The recommendation is option 3, because originals stay immutable and content-addressed while records stay queryable. The sketch in [ARCHITECTURE.md](../ARCHITECTURE.md#project-directory) is that recommendation. It is not an accepted project format.

## Consequences

- P1 implements a store only after Q-ENG-01 is closed, or keeps the store behind a decision that answers it.
- The stored schema is version `1`. The first change away from that description ships with a migration and migration tests.
- Changing the layout later is a project-format change and requires stop-and-ask.

## Acceptance

The Decision section above records the 2026-10-07 proposal, including the sentence that the recommendation was not accepted. This section is the acceptance. It does not replace that proposal text.

Accepted on 2026-12-16. Andu chose option 3. SQLite records use the standard-library `sqlite3` module. Original images are content-addressed files. Append-only storage is enforced by triggers that reject UPDATE and DELETE on hypothesis tables. This acceptance closes [Q-ENG-01](../OPEN_QUESTIONS.md#q-eng-01). It names that store shape and does not write the schema, the triggers, or a migration. No new runtime dependency is added.

## Related

- [Q-ENG-01](../OPEN_QUESTIONS.md#q-eng-01)
- [Q-ENG-02](../OPEN_QUESTIONS.md#q-eng-02)
- [ADR 0006](0006-append-only-hypotheses.md)
