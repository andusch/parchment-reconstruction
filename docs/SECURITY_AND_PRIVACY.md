# Security and privacy

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 has a review window and a workbench window and does not meet its exit criteria. P8 is not started.
- This file is the privacy policy
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)
- Open-question index: [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md)

Later changes to this policy require stop-and-ask under the agent rules in [AGENTS.md](../AGENTS.md).

## Assets

The sensitive assets are unpublished source images and the integrity of the evidence chain built from them. Images may be uncatalogued, under a museum or archive agreement, or culturally restricted. Derived hypotheses matter because a silent edit can be mistaken for observation.

Operator names typed into validation records and sidecars are personal data. How exports treat them is [Q-PRI-02](#q-pri-02).

## Scope of the threat model

The workbench is a single-user local tool. The person at the machine is trusted. This policy addresses accidental disclosure and silent alteration of evidence. It does not treat remote multi-user attacks as the design center.

The workbench is a local application. It has no telemetry endpoint and no account system.

## Threats

- **Accidental commit.** A source image, a project database, or an export is added to Git.
- **Agent ingestion.** An assistant session reads `data/`, `scans/`, `real_data/`, a TIFF, or a model-weight file and copies content into a transcript or a commit.
- **Cloud-sync folders.** A project directory placed under a synced desktop or drive uploads unpublished images. The app warns when the path is under a known sync root ([Q-PRI-01](#q-pri-01), [ADR-0018](adr/0018-sync-root-warning.md)). `prw sync-check` reports a known root and does not refuse. `prw project init` and opening a project with `info` or `verify` run the same check. An export directory or a model-cache path is checked when that path is passed. The check does not refuse. This build does not write an export and does not build a model cache.
- **Logs.** A log line includes a full path, pixel values, or a reading presented without its epistemic class.
- **Implicit or unpinned downloads.** An HTR library checks a license server, or a process fetches weights without a user request, from a host other than `zenodo.org`, or without the pin [ADR-0019](adr/0019-htr-weight-fetch.md) requires. [ADR-0001](adr/0001-local-only-processing.md) still forbids every other network call. The one approved action is a user-initiated HTTPS GET of the pinned file. It is not implemented in this checkout. See [ADR-0010](adr/0010-local-greek-htr-runtime.md).
- **Export.** A bundle leaves the machine with unpublished images or with hypotheses labeled as the original text.

## Controls

- [`.gitignore`](../.gitignore) excludes `data/`, `scans/`, `real_data/`, TIFF sources, `models/`, `exports/`, and the listed weight extensions. Exclusion is not a substitute for care when force-adding files.
- Agents do not read those paths. Tests, when they exist, use synthetic fixtures. See [AGENTS.md](../AGENTS.md).
- Logs record identifiers and hashes. They omit pixel buffers and omit source-file paths when an id is enough.
- The default process has no telemetry and no auto-update network call. It has no network client except the explicit model fetch approved by [ADR-0019](adr/0019-htr-weight-fetch.md). The fetch command is `prw model fetch`. CI and tests do not run it. See [ARCHITECTURE.md](ARCHITECTURE.md).
- The approved fetch is one user-initiated HTTPS GET of `medium.safetensors` from `zenodo.org`. The request carries no project data. CI and tests do not perform it. Weights stay out of Git (`models/`, `*.safetensors`). The cache directory is outside the checkout. A cache under a known sync root is in the warning scope of [ADR-0018](adr/0018-sync-root-warning.md). This checkout does not fetch into that cache.
- Model files stay on the local machine and are recorded by hash in the provenance envelope. The SHA-256 pin is `15313b51ace64cbfa81f8f6ef25ad64f04e5a6fb7f7823e67b107527bc081ac9`, confirmed against Zenodo MD5 `e3411a453ce3b9e9efae3f8631d85762`.
- Exports are labeled as hypotheses and carry epistemic class, text status, and hashes. The scholar chooses what leaves the machine.
- Source bytes stay immutable. Validation decisions do not overwrite hypotheses. Checksums are verified before use.
- A project path under a known sync root draws a warning. The app does not refuse to create the project. `prw sync-check PATH` reports a known root ([ADR-0018](adr/0018-sync-root-warning.md)). `prw project init`, `info`, and `verify` run the same check on the project path, and on an export directory or a model-cache path when that path is passed.
- A museum or archive restriction, if the project must store one, is [Q-PRI-03](#q-pri-03). No such field is defined.

## What the local user controls

The project directory is the retention boundary. Removing the directory removes the local copy. The application does not send a project copy elsewhere. [ADR-0019](adr/0019-htr-weight-fetch.md) approves one GET of a weight file and states that the request carries no project data. That GET is not in this checkout.

## Open questions

### Q-PRI-01

Should the app warn when the project directory is inside a cloud-sync folder?

Closed by [ADR-0018](adr/0018-sync-root-warning.md). Andu decided on 9 December 2026 (Asia/Hong_Kong). Warn when the path is under a known sync root. Project creation is not refused. `prw sync-check` reports a known root. `prw project init` and opening a project run the same check. An export directory or a model-cache path is checked when that path is passed. This build does not write an export and does not build a model cache. A missed or wrong detection does not make a sync folder safe.

- Blocks: nothing further for the warning policy. The warning is shown on project creation and on open. It is also shown for an export directory or a model-cache path when that path is passed.

### Q-PRI-02

Must exports be able to omit operator names?

Names in decisions and sidecars identify who recorded evidence. They are also personal data in a bundle that may be shared.

- Options: exports include actor strings; exports have a switch that omits them; actor strings are never stored.
- Blocks: P8. Until it closes, the data model allows an actor field and this policy treats the name as optional personal data.

### Q-PRI-03

Do museum or archive agreements need an access-restriction field on a project?

Some captures may be stored locally and still be contractually barred from export or from being shown to a wider group.

- Options: no field, with restrictions handled outside the tool; a free-text restriction note that export must display; a structured flag that blocks export until the operator confirms.
- Blocks: any P8 access-control behavior. No restriction field is stored.
