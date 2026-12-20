# ADR 0018: Warn when a project path is under a known sync root

- Status: Accepted
- Date: 2026-12-09

## Context

[Q-PRI-01](../OPEN_QUESTIONS.md#q-pri-01) asked whether the app should warn when the project directory is inside a cloud-sync folder. A project under a sync root can upload unpublished images. Detecting sync roots is platform-specific and can be wrong. The options were a warning, documentation with no detection, or a refusal to create the project. This file is a change to the privacy policy in [SECURITY_AND_PRIVACY.md](../SECURITY_AND_PRIVACY.md). Andu decided on 9 December 2026 (Asia/Hong_Kong).

## Decision

Warn when the path is under a known sync root. Project creation is not refused. A missed or wrong detection does not make a sync folder safe. The warning is the control.

This record does not implement detection. Pilot-05 writes no project directory and does not detect a sync folder.

## Consequences

- [Q-PRI-01](../OPEN_QUESTIONS.md#q-pri-01) is closed.
- The P7 warning is not implemented by this record. `prw sync-check` and `prw project` warn and do not refuse. P7's official exit criteria are met.
- The operator remains responsible for the directory. The warning does not make a folder safe.
- [Q-PRI-02](../OPEN_QUESTIONS.md#q-pri-02) is closed by [ADR 0021](0021-export-omits-actor-strings.md). [Q-PRI-03](../OPEN_QUESTIONS.md#q-pri-03) is closed by [ADR 0022](0022-free-text-restriction-note.md). This record stays Accepted.

## Amendment

- Date: 2026-12-16
- Status stays Accepted.
- Andu accepted the wider scope: the same warning covers the export directory and the model cache directory.
- `prw.syncroot` and `prw sync-check PATH` report a known root and do not refuse. Project creation, export, and the model cache do not call them yet.

## Related

- [SECURITY_AND_PRIVACY.md](../SECURITY_AND_PRIVACY.md#q-pri-01)
- [ADR 0001](0001-local-only-processing.md)
- [Q-PRI-01](../OPEN_QUESTIONS.md#q-pri-01)
