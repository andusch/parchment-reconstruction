# Architecture

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is not started.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)
- Open-question index: [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md)

## Context

The workbench is a local desktop application. Scholars import scans, inspect ranked hypotheses, and record validation decisions. The package is `src/prw`. The headless CLI and the Qt shells call the same use cases. The default process has no network client except the explicit model fetch approved by [ADR-0019](adr/0019-htr-weight-fetch.md). The fetch command is `prw model fetch`. CI and tests do not run it.

## Non-goals

This document does not choose a geometry library. That choice is [Q-ENG-04](#q-eng-04). The project store is [Q-ENG-01](#q-eng-01), closed by [ADR-0007](adr/0007-project-persistence.md): SQLite records through the standard-library `sqlite3` module, content-addressed original files, and append-only triggers that reject UPDATE and DELETE on hypothesis tables. The store is `prw.store`. The HTR runtime is [Q-ENG-03](#q-eng-03), closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md). [P5-02](../tasks/P5-02.md) adds Kraken >= 7.1.0 in the optional `htr` group. That group is not installed by default, and the default process does not download weights. The TIFF reader is [Q-ENG-05](#q-eng-05), closed by [ADR-0014](adr/0014-stdlib-lossless-tiff.md). Packaging is [Q-ENG-02](#q-eng-02), closed by [P1-01](../tasks/P1-01.md). The default process has no network client except the explicit model fetch approved by [ADR-0019](adr/0019-htr-weight-fetch.md). The fetch command is `prw model fetch`. CI and tests do not run it. See [ADR-0001](adr/0001-local-only-processing.md).

## Layering

```mermaid
flowchart LR
  qt[QtShell]
  cli[HeadlessCLI]
  workers[LocalWorkers]
  usecases[UseCases]
  domain[DomainModel]
  adapters[LocalAdapters]
  qt --> workers
  workers --> usecases
  cli --> usecases
  usecases --> domain
  usecases --> adapters
```

- **Qt shell.** Presents hypotheses, epistemic class, and text status. It shows rank inside one hypothesis type and one channel. It never displays a cross-type total order. It does not run detection, search, or HTR on the UI thread. [ADR-0005](adr/0005-qt-shell-and-headless-core.md). The Pilot-05 window shows ranked joins only and still runs rank on a Qt thread. Readings and assemblies remain unimplemented. The workbench rank can run in `python -m prw.worker` when `--executor process` is set. The default executor is `thread`. [ADR-0015](adr/0015-thin-review-window.md).
- **Headless CLI.** Calls the same use cases as the shell. Benchmarks and ingest can run without Qt.
- **Local workers.** Run expensive use cases off the UI thread. P7 uses a worker process that calls the same use-case entry points as the CLI ([Q-ENG-06](#q-eng-06)). `python -m prw.worker` speaks that protocol. The review window still runs rank on a Qt thread. The workbench default executor is `thread`. `--executor process` starts the worker.
- **Use cases.** Import, verify, detect, rank joins, assemble, recognize text, score language, print the declared weighted sum, record decisions, and export. Rank joins stays on the physical channel.
- **Domain model.** Entities in [DATA_MODEL.md](DATA_MODEL.md). Hypothesis ranking and epistemic class live here.
- **Local adapters.** Filesystem project store, image reading, and the HTR runtime named in [ADR-0010](adr/0010-local-greek-htr-runtime.md). [P5-02](../tasks/P5-02.md) wires that runtime for one operator-supplied line image. Adapters do not open network connections except the explicit model fetch approved by [ADR-0019](adr/0019-htr-weight-fetch.md). The fetch command is `prw model fetch`. CI and tests do not run it.

## Future package boundaries

The import package is `prw` (distribution `parchment-workbench`). The minimum Python version is 3.12. See [Q-ENG-02](#q-eng-02). Boundaries inside that package:

| Boundary | Responsibility |
| --- | --- |
| `ingest` | Copy source bytes into the project store, compute and verify SHA-256, write sidecars and protocol exceptions. |
| `calibration` | Record scale observations and the transform between pixel and millimetre frames. |
| `fragments` | Fragment outlines and text-region geometry. |
| `joins` | Pairwise join hypotheses and the `physical` score channel. |
| `assemblies` | Top-N page placements in `page_global_mm`. |
| `htr` | Local Ancient Greek HTR, stored as text status `ocr_inferred`, class `interpretation`, producer `machine`. |
| `language` | The `language` score channel on hypotheses the physical search admitted. [P6-02](../tasks/P6-02.md) implements `admitted_reading_language` version `1`. [P6-03](../tasks/P6-03.md) reports language-score quality on a synthetic fixture. |
| `validation` | Append validation decisions and scholarly restorations. |
| `export` | Write an auditable bundle. |
| `store` | Read and write the project directory. Schema version lives here. |

Use cases call these boundaries. The Qt shell does not import algorithm modules except through a use case.

## Project directory

This layout is the accepted project format under [ADR-0007](adr/0007-project-persistence.md) option 3, which closes [Q-ENG-01](#q-eng-01). Records live in `records.sqlite` through the standard-library `sqlite3` module. Originals are content-addressed files. Append-only storage is triggers that reject UPDATE and DELETE on hypothesis tables. `prw.store` writes the directory. `migrate_0_to_1` creates schema version 1 on an empty database from the frozen version 1 DDL. `migrate_1_to_2` adds the schema version 2 columns and the working-reconstruction table. `migrate_2_to_3` adds the append-only restriction-note table. A new project runs all three. The tables are the entities in [DATA_MODEL.md](DATA_MODEL.md).

```text
project/
  manifest.json
  records.sqlite
  originals/
  observations/
  runs/
  validations/
  exports/
```

- `manifest.json` records project identity and `schema_version: 3`. Opening a schema version 1 or 2 project migrates it and rewrites that field.
- `records.sqlite` stores every current entity. Hypothesis tables reject UPDATE and DELETE.
- `originals/` stores the authoritative immutable bytes under a content-addressed name derived from the SHA-256. After ingest, later reads use this copy. The path does not encode a join, a page, or a reading.
- `observations/`, `runs/`, and `validations/` are directories in this layout. Schema version 1 stores those records in `records.sqlite`, not as files in the directories.
- `exports/` is a directory the operator may name as `prw export --out`. Export does not write there unless that path is named.

A path is an address. Scientific conclusions live in records, not in path segments.

## Threading and cancellation

The Qt UI thread paints, routes input, and displays progress. Detection, join search, assembly search, and HTR run on local workers. A run accepts a cancellation request and stops producing further hypotheses. Hypotheses already written stay written. Partial work is an algorithm run with `status: cancelled` or `status: failed`, not a silent abort. That row is written once. Its id includes an `attempt_id`, so a later completed run of the same inputs is a different row and can be stored beside it. Those partial hypotheses are excluded from the reproducibility claim and from ranking.

## Determinism

`code_version` is the git SHA of the producing code. A deterministic algorithm omits `random_seed`. An algorithm that uses randomness receives a seed in the request and copies it into the provenance envelope. A repeated completed call with the same algorithm name, source hashes, parameter hash, algorithm version, code version, model hash, and seed, including a matching absence of seed, produces the same ranked hypothesis content inside each `(run, hypothesis_type, channel)`, under the same completed-run id. The id array is defined in the [data model](DATA_MODEL.md#algorithmrun). A cancelled or failed call with those same inputs does not take that id. Calling an unseeded random generator is a defect.

## Dependency and license gate

A runtime dependency is added only with a documented reason and license, and only after implementation approval when the dependency implies a network download or a privacy-policy change. The HTR runtime choice is [Q-ENG-03](#q-eng-03), closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md). [P5-02](../tasks/P5-02.md) adds Kraken >= 7.1.0 in the optional `htr` group and records the Apache-2.0 package license. The group is not a default group, and installing it is not a weight download. Geometry remains [Q-ENG-04](#q-eng-04). TIFF reading uses the Python standard library, as closed by [Q-ENG-05](#q-eng-05). The review window adds PySide6-Essentials in the `ui` group. Its reason and license are [ADR-0015](adr/0015-thin-review-window.md). `project.dependencies` stays empty. The headless console does not import PySide6. It imports Kraken only when `recognize` or `character-error --model` runs and the `htr` group is installed. The explicit model fetch adds no runtime dependency. The later GET uses `urllib` from the standard library. Kraken (Apache-2.0) and PyTorch stay in the optional `htr` group. The weight license stays Apache-2.0, as [ADR-0010](adr/0010-local-greek-htr-runtime.md) records.

## Error policy

- Checksum mismatch, missing bytes, and unsupported modalities fail the affected source visibly. A checksum mismatch is an `IntegrityFailure`. It is not observed evidence, and it produces no hypotheses for that source.
- Exceptions propagate with their cause. Bare swallowing is forbidden.
- A use case returns a real result or a structured failure. It does not return a placeholder outline, a fake reading, or an empty success.
- The default process embeds no network client except the explicit model fetch approved by [ADR-0019](adr/0019-htr-weight-fetch.md). The fetch command is `prw model fetch`. CI and tests do not run it.

## Which ADR owns each structural choice

| Choice | ADR | Status |
| --- | --- | --- |
| No network in the default process | [0001](adr/0001-local-only-processing.md) | Accepted |
| Three coordinate frames | [0002](adr/0002-three-coordinate-frames.md) | Accepted |
| Epistemic classes and ranked hypotheses | [0003](adr/0003-evidence-classes-and-ranked-hypotheses.md) | Accepted |
| Immutable sources and provenance | [0004](adr/0004-immutable-sources-and-provenance.md) | Accepted |
| Qt shell, headless core, off-thread work | [0005](adr/0005-qt-shell-and-headless-core.md) | Accepted |
| Append-only hypotheses | [0006](adr/0006-append-only-hypotheses.md) | Accepted |
| Project persistence | [0007](adr/0007-project-persistence.md) | Accepted |
| Rigid rectangular page | [0008](adr/0008-rigid-rectangular-page.md) | Proposed |
| Separate score channels | [0009](adr/0009-separate-score-channels.md) | Accepted |
| Local Greek HTR runtime | [0010](adr/0010-local-greek-htr-runtime.md) | Accepted |
| Frame conventions | [0011](adr/0011-frame-conventions.md) | Accepted |
| Export types | [0012](adr/0012-export-types.md) | Accepted |
| Human outline correction | [0013](adr/0013-human-outline-correction.md) | Accepted |
| Standard-library lossless TIFF | [0014](adr/0014-stdlib-lossless-tiff.md) | Accepted |
| Thin review window | [0015](adr/0015-thin-review-window.md) | Accepted |
| Pixel-space review list | [0016](adr/0016-pixel-space-review-list.md) | Accepted |
| Canvas edits as new placement revisions | [0017](adr/0017-canvas-placement-revisions.md) | Accepted |
| Warn on a known sync root | [0018](adr/0018-sync-root-warning.md) | Accepted |
| Explicit model-weight fetch | [0019](adr/0019-htr-weight-fetch.md) | Accepted |
| Export omits actor strings by default | [0021](adr/0021-export-omits-actor-strings.md) | Accepted |
| Free-text restriction note on export | [0022](adr/0022-free-text-restriction-note.md) | Accepted |
| Export emits unlabeled gap markers | [0023](adr/0023-unlabeled-gap-markers.md) | Accepted |
| Scholarly restoration authoring out of P8 v1 | [0024](adr/0024-restoration-authoring-out-of-p8-v1.md) | Accepted |

## Open questions

### Q-ENG-01

Content-addressed files, SQLite, or both?

Closed by [ADR-0007](adr/0007-project-persistence.md). Andu decided on 2026-12-16. Option 3. SQLite records use the standard-library `sqlite3` module. Original images are content-addressed files. Append-only storage is enforced by triggers that reject UPDATE and DELETE on hypothesis tables. The store is the project format. Changing it later requires a migration and stop-and-ask. This close-out does not write the schema, the triggers, or a migration. No new runtime dependency is added.

- Options: a directory of content-addressed files plus JSON records; a single SQLite database with originals stored as files beside it; SQLite for records and content-addressed files for originals, which is the layout sketched above.
- Blocks: nothing further for the project-format choice. Schema version 1 is `prw.store`. Pilot-05 keeps the review session in memory unless a caller opens a project. Changing the layout later still requires a migration and stop-and-ask.

### Q-ENG-02

What is the minimum Python version and the packaging layout?

Closed by [P1-01](../tasks/P1-01.md). No ADR: the question does not touch evidence semantics, project format, a public API, or privacy policy. Minimum Python is 3.12. The layout is `src/`. The distribution name is `parchment-workbench`. The import package is `prw`.

- Blocks: nothing further for packaging. The project format is accepted by [ADR-0007](adr/0007-project-persistence.md), which closes [Q-ENG-01](#q-eng-01). Schema version 1 is `prw.store`. TIFF reading is [Q-ENG-05](#q-eng-05), closed by [ADR-0014](adr/0014-stdlib-lossless-tiff.md).

### Q-ENG-03

HTR runtime: ONNX Runtime, PyTorch, or an external local binary?

Closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md) and [P5-01](../tasks/P5-01.md). The product-facing HTR runtime is Kraken >= 7.1.0. This supersedes an earlier lean toward PyTorch with local weights. Kraken uses PyTorch underneath. A first-party `torch.load` trainer is not the runtime. Weights are the local file `medium.safetensors` (PP-OCRv6 medium). The default process does not download them. [P5-02](../tasks/P5-02.md) adds Kraken >= 7.1.0 in the optional `htr` group and the unfrozen `recognize` command. The group is not a default group. The Kraken package license is Apache-2.0, recorded on that ticket. A weight download remains a separate approval. The weight license is Apache-2.0, recorded in the ADR. The model was chosen because it is the licensed multi-corpus Ancient Greek handwriting model. Licensed alternatives that were found are also Kraken models. The only native `.pt` candidate found had no license on its model card. Approved by [ADR-0019](adr/0019-htr-weight-fetch.md): one user-initiated HTTPS GET of `medium.safetensors` from zenodo.org. The SHA-256 pin is in `prw.model_cache`, confirmed against Zenodo MD5 `e3411a453ce3b9e9efae3f8631d85762`.

- Blocks: nothing further for the runtime choice. [Q-SCI-16](EVALUATION.md#q-sci-16) is closed by [P5-03](../tasks/P5-03.md). The abbreviation policy is frozen. [P5-04](../tasks/P5-04.md) reports character error rate on a frozen synthetic line fixture. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. P5's official exit criteria are met. [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block that exit.

### Q-ENG-04

Geometry library versus an in-house implementation, including license?

Join and assembly geometry need robust polygons. A library adds a license obligation.

- Options: an in-house implementation of the rigid operations the algorithm contract needs; a documented geometry library chosen with its license at implementation time.
- Blocks: P3 and P4 implementation choices. The algorithm contract does not name a library.

### Q-ENG-05

Which TIFF and image libraries are allowed, including license?

Closed by [ADR-0014](adr/0014-stdlib-lossless-tiff.md) and [PILOT-03](../tasks/PILOT-03.md). No new runtime dependency. Classic lossless TIFF is read with the standard library. The synthetic fixture layout keeps decoder `synthetic_uncompressed_tiff` version `1`. Other accepted masters use `lossless_tiff` version `1`.

- Blocks: nothing further for the TIFF library. Layouts the pixel commands still refuse are listed in that ADR and in [pilot-import-path.md](pilot-import-path.md). The project format is [ADR-0007](adr/0007-project-persistence.md), which closes [Q-ENG-01](#q-eng-01). Schema version 1 is `prw.store`.

### Q-ENG-06

Worker thread or worker process for expensive jobs?

Closed on 9 December 2026 (Asia/Hong_Kong). Andu decided. No ADR: the decision does not touch evidence semantics, project format, a public API, or privacy policy. [ADR-0005](adr/0005-qt-shell-and-headless-core.md) already requires work off the UI thread and does not choose the isolation mechanism. This decision chooses a process for P7. A worker process calls the same use-case entry points as the CLI. The current review window still runs rank on a Qt thread. This close-out does not change that runtime and does not add a worker process. See [ADR-0015](adr/0015-thin-review-window.md).

- Blocks: nothing further for the isolation mechanism. The process is `python -m prw.worker`. The default workbench executor stays `thread`. P1 CLI work can still run in the foreground process.
