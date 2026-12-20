# ADR 0022: Free-text restriction note on export

- Status: Accepted
- Date: 2026-12-20

## Context

[Q-PRI-03](../SECURITY_AND_PRIVACY.md#q-pri-03) asked whether museum or archive agreements need an access-restriction field on a project. Some captures may be stored locally and still be contractually barred from export or from being shown to a wider group. No restriction field is stored on this checkout. Andu accepted D12 on 2026-12-16: a free-text restriction note on the project that every export displays, with no blocking flag. This record is that privacy-policy decision. It does not add the field and does not write an export.

## Decision

A project may store a free-text restriction note. Every export displays that note. When no note is stored, every export states that no restriction note is stored.

The note does not block export. There is no structured flag that refuses export until the operator confirms. The operator remains responsible for the agreement. Displaying the note is the control.

The storage shape of the note is a later project-format choice. This record requires that the note live on the project and that a change leave a readable history.

## Consequences

- [Q-PRI-03](../OPEN_QUESTIONS.md#q-pri-03) is closed.
- P8 access-restriction behavior is display of the note. Export is not refused by the note.
- A later ticket that stores the note is a project-format change and needs a migration if the schema or `manifest.json` changes.
- [ADR 0018](0018-sync-root-warning.md) stays Accepted. The sync-root warning still does not refuse.

## Related

- [Q-PRI-03](../SECURITY_AND_PRIVACY.md#q-pri-03)
- [SECURITY_AND_PRIVACY.md](../SECURITY_AND_PRIVACY.md)
- [ADR 0012](0012-export-types.md)
- [ADR 0007](0007-project-persistence.md)
