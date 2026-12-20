# Roadmap

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)

Active means this file describes the current tree. Open questions stay open. Phases are ordered by dependency. This document sets no dates. From P1 onward, a phase that changes a stored schema includes a migration and migration tests. A phase that changes an algorithm includes a benchmark comparison, as defined in [EVALUATION.md](EVALUATION.md).

P0, P1, P2, and P3 tickets are Done. P4 tickets are Done. Assembly search, assembly rank, placement error, and end-to-end join presence are headless commands. [P5-02](../tasks/P5-02.md) adds the unfrozen `recognize` command: Kraken >= 7.1.0 in the optional `htr` group, local PP-OCRv6 medium weights, and `ocr_inferred` graphemes in Unicode NFC. The default process does not download weights. P7 records an explicit fetch in [ADR-0019](adr/0019-htr-weight-fetch.md). The fetch command is `prw model fetch`. CI and tests do not run it, and P5's recognizer still does not download. [P5-03](../tasks/P5-03.md) closes [Q-SCI-16](EVALUATION.md#q-sci-16). The abbreviation policy is frozen. [P5-04](../tasks/P5-04.md) reports character error rate on a frozen synthetic line fixture. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the PP-OCRv6 medium model card. The card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations only and are not compared with this figure. P5's official exit criteria are met. [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block that exit. [Q-SCI-15](EVALUATION.md#q-sci-15) still blocks an accuracy claim on a real manuscript. [P6-01](../tasks/P6-01.md) closed [Q-SCI-05](ALGORITHM.md#q-sci-05) and [Q-SCI-09](ALGORITHM.md#q-sci-09) and accepted [ADR-0009](adr/0009-separate-score-channels.md) option 2. [P6-02](../tasks/P6-02.md) implements the `language` channel as `admitted_reading_language` version `1`. [P6-03](../tasks/P6-03.md) reports language-score quality. [P6-04](../tasks/P6-04.md) propagates calibration uncertainty into `physical` scores. [P6-05](../tasks/P6-05.md) implements `declared_weighted_sum` version `1`. Rank joins stays on the `physical` channel. P6's official exit criteria are met. P7's official exit criteria are met. P8's official exit criteria are met. `prw export` writes a scholarly bundle. A CLI command that writes a human outline stays later. The project directory is written by `prw project`.

Closing a question that touches public APIs, project format, privacy policy, or evidence semantics requires an ADR and an explicit decision. See [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md).

## P0

**Goal.** Publish the documentation set, the ADRs, the ticket template, and the scoped Cursor rules.

**Exit criteria.**

- The reading order in [README.md](../README.md) resolves.
- These documents exist: [PRD.md](PRD.md), [SCAN_PROTOCOL.md](SCAN_PROTOCOL.md), [ARCHITECTURE.md](ARCHITECTURE.md), [DATA_MODEL.md](DATA_MODEL.md), [ALGORITHM.md](ALGORITHM.md), [EVALUATION.md](EVALUATION.md), [SECURITY_AND_PRIVACY.md](SECURITY_AND_PRIVACY.md), [RISK_REGISTER.md](RISK_REGISTER.md), this roadmap, and [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md).
- [docs/adr/](adr/README.md) contains ADR 0001 through ADR 0012 with the Accepted and Proposed statuses in the ADR index.
- [docs/templates/task-ticket.md](templates/task-ticket.md) exists.
- Six scoped rules exist under `.cursor/rules/`.
- Question IDs in the index match the owning documents.
- No application tree exists: no `src/`, no `pyproject.toml`, no tests, and no model weights.

**Non-goals.** Implementing FR-1 through FR-6, or choosing an HTR model.

**Blocked by.** Nothing further inside P0. Questions closed by an accepted ADR stay closed. The remaining questions in the index stay open on exit.

Tickets [P0-01](../tasks/P0-01.md) through [P0-06](../tasks/P0-06.md) are Done. The no-application-tree criterion was the P0 exit. P1 added `src/` and `pyproject.toml`.

## P1

**Goal.** Add the package, ingest, checksum verification, coordinate frames, the provenance envelope, a synthetic fixture generator, and a CLI.

**Exit criteria.** A local folder of synthetic files can be ingested, hashed, and rejected on checksum mismatch. A frame record names its kind, origin, and axes. A run writes a provenance envelope. The fixture generator emits the manifest required by [EVALUATION.md](EVALUATION.md). The CLI calls these use cases without Qt.

**Non-goals.** Detector quality claims, join ranking, HTR, and a GUI.

**Blocked by.** Nothing further from [Q-ENG-01](ARCHITECTURE.md#q-eng-01). [ADR-0007](adr/0007-project-persistence.md) option 3 accepts the project format: SQLite records through the standard-library `sqlite3` module, content-addressed original files, and append-only triggers that reject UPDATE and DELETE on hypothesis tables. P1 did not write that store. Millimetre origin and axes are [ADR-0011](adr/0011-frame-conventions.md). [Q-PRD-02](PRD.md#q-prd-02) may be followed only as a labeled working assumption.

Packaging ([Q-ENG-02](ARCHITECTURE.md#q-eng-02)) is closed by [P1-01](../tasks/P1-01.md). The TIFF library ([Q-ENG-05](ARCHITECTURE.md#q-eng-05)) is closed by [ADR-0014](adr/0014-stdlib-lossless-tiff.md).

Tickets [P1-01](../tasks/P1-01.md) through [P1-08](../tasks/P1-08.md) are Done.

## P2

**Goal.** Produce fragment outlines and accept human corrections as new records.

**Exit criteria.** An outline revision is stored as epistemic class `interpretation` and producer `machine`, with provenance. A correction, if the product allows one, does not overwrite the machine outline or the source pixels. Synthetic outline agreement can be computed against generator polygons.

**Non-goals.** An accuracy claim against human outlines, and any use of ruling, pricking, or hair/flesh side.

**Blocked by.** [Q-SCI-17](EVALUATION.md#q-sci-17) for any accuracy claim. [Q-PRD-10](PRD.md#q-prd-10) for those extra physical features.

Tickets: [P2-01](../tasks/P2-01.md) outline records, [P2-02](../tasks/P2-02.md) fixture TIFF samples, [P2-03](../tasks/P2-03.md) one-fragment segmentation, [P2-04](../tasks/P2-04.md) caller-supplied scale, [P2-05](../tasks/P2-05.md) synthetic outline agreement, [P2-06](../tasks/P2-06.md) human correction, and [P2-07](../tasks/P2-07.md) headless CLI. Those tickets are Done. [P2-06](../tasks/P2-06.md) is Done under [ADR-0013](adr/0013-human-outline-correction.md).

## P3

**Goal.** Rank pairwise joins on synthetic tears.

**Exit criteria.** A local benchmark record under `benchmarks/` reports join recall at a predeclared K against the frozen `BenchmarkLabel` store, compared with the previous record when one exists.

**Non-goals.** A claim about historical joins on real parchment. A triple-fragment hypothesis type.

**Blocked by.** [Q-SCI-07](ALGORITHM.md#q-sci-07) only if a triple-fragment type is required. Pairwise joins may proceed under the labeled proposal. [Q-SCI-19](ALGORITHM.md#q-sci-19) blocks using hair and flesh side. [Q-PRD-07](PRD.md#q-prd-07) blocks a capacity or performance target.

Tickets: [P3-01](../tasks/P3-01.md) catalogued fragments, [P3-02](../tasks/P3-02.md) join records, [P3-03](../tasks/P3-03.md) chord edges, [P3-04](../tasks/P3-04.md) pairwise proposals, [P3-05](../tasks/P3-05.md) physical rank, [P3-06](../tasks/P3-06.md) outline invalidation, [P3-07](../tasks/P3-07.md) join recall at K, and [P3-08](../tasks/P3-08.md) headless CLI. Those tickets are Done.

**Pilot-06.** [PILOT-06](../tasks/PILOT-06.md) records one synthetic pool whose `prw rank` list has join hypotheses, and the `prw-review` flags that load it. The operator note is [pilot-multi-fragment-pool.md](pilot-multi-fragment-pool.md). The rows stay hypotheses. The recall exit criterion above is unchanged.

**Pilot-07.** [PILOT-07](../tasks/PILOT-07.md) adds [samples/fragmented-leaf](../samples/fragmented-leaf/README.md), a one-command way to materialize that leaf outside the checkout, and records `prw-review` in the verify-prw feature map. The rows stay hypotheses.

## P4

**Goal.** Search top-N page assemblies on the synthetic fixture.

**Exit criteria.** Assemblies are rigid, non-overlapping placements in a hypothesized rectangle. Placement error and end-to-end join presence are reported at predeclared N. No near-duplicate filter runs unless distinctness has been defined.

**Non-goals.** A scientific claim about real parchment beyond the synthetic fixture. Rolls and non-rigid warps.

**Blocked by.** [Q-SCI-02](ALGORITHM.md#q-sci-02), [Q-SCI-03](ALGORITHM.md#q-sci-03), and [Q-SCI-08](ALGORITHM.md#q-sci-08) for any scientific claim beyond the synthetic fixture. [Q-SCI-01](ALGORITHM.md#q-sci-01) and [Q-SCI-20](ALGORITHM.md#q-sci-20) block claims outside the rigid-leaf proposal. [Q-PRD-03](PRD.md#q-prd-03) blocks face constraints.

Tickets: [P4-01](../tasks/P4-01.md) page placements, [P4-02](../tasks/P4-02.md) screening events, [P4-03](../tasks/P4-03.md) assembly rank, [P4-04](../tasks/P4-04.md) rigid search, [P4-05](../tasks/P4-05.md) placement error, [P4-06](../tasks/P4-06.md) end-to-end join presence, and [P4-07](../tasks/P4-07.md) headless CLI. Those tickets are Done. The headless commands are `assemble`, `assembly-rank`, `placement-error`, and `join-presence`.

## P5

**Goal.** Run local Ancient Greek HTR on line images and store `ocr_inferred` graphemes.

**Exit criteria.** The run records the model hash and uses no network call. Graphemes are stored as `ocr_inferred`. A character error rate is reported only when its Unicode policy was frozen before the run.

**Non-goals.** Renaming `ocr_inferred`. Treating model scores as probabilities. A network fetch of weights. That last item is P5's own record: the recognizer never downloads. P7 adds an explicit fetch in [ADR-0019](adr/0019-htr-weight-fetch.md). That fetch is not part of P5 and is not in this checkout.

**Blocked by.** Nothing in [Q-SCI-04](ALGORITHM.md#q-sci-04), [Q-SCI-14](ALGORITHM.md#q-sci-14), [Q-ENG-03](ARCHITECTURE.md#q-eng-03), or [Q-SCI-16](EVALUATION.md#q-sci-16). The first three are closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md) and [P5-01](../tasks/P5-01.md). [Q-SCI-16](EVALUATION.md#q-sci-16) is closed by [P5-03](../tasks/P5-03.md). The abbreviation policy was frozen before the reportable run. [P5-04](../tasks/P5-04.md) meets the character-error exit criterion on a frozen synthetic line fixture. The scored total is edit distance 1 over reference length 22. That number does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. The default process still does not download weights ([ADR-0001](adr/0001-local-only-processing.md)). P7 adds an explicit fetch in [ADR-0019](adr/0019-htr-weight-fetch.md). P5's recognizer still does not download weights. The fetch command is `prw model fetch`. CI and tests do not run it. The Greek storage rules are unchanged. The chosen model emits Unicode NFD. [P5-02](../tasks/P5-02.md) normalizes that output to NFC before storage. [Q-SCI-06](DATA_MODEL.md#q-sci-06) blocks a show-through representation and does not block this exit. [Q-SCI-13](DATA_MODEL.md#q-sci-13) blocks emitting lacunae as a finer status and does not block this exit. [Q-SCI-15](EVALUATION.md#q-sci-15) still blocks an accuracy claim on a real manuscript.

Ticket [P5-01](../tasks/P5-01.md) is Done. It records the runtime decision. Ticket [P5-02](../tasks/P5-02.md) adds the unfrozen `recognize` command and the optional `htr` group. The operator supplies the line image and a local `medium.safetensors`. This slice does not detect lines and does not write an `htr` score. Ticket [P5-03](../tasks/P5-03.md) is Done. It freezes the abbreviation policy and reports no number of its own. Ticket [P5-04](../tasks/P5-04.md) is Done. The unfrozen command is `character-error`. P5's official exit criteria are met.

## P6

**Goal.** Add the `language` score channel on hypotheses the physical search already admitted.

**Exit criteria.** Supplied-text inclusion is accepted. Language scoring may use supplied letters only with an explicit label and a recorded treatment ([Q-SCI-05](ALGORITHM.md#q-sci-05), closed by [P6-01](../tasks/P6-01.md)). The fusion policy is accepted. The accepted default sort is a declared weighted sum in the parameter blob ([Q-SCI-09](ALGORITHM.md#q-sci-09), [ADR-0009](adr/0009-separate-score-channels.md) option 2). [P6-02](../tasks/P6-02.md) implements the `language` channel. [P6-03](../tasks/P6-03.md) reports language-score quality with the metric in [EVALUATION.md](EVALUATION.md), not as character error rate. [P6-04](../tasks/P6-04.md) propagates calibration uncertainty into `physical` scores. [P6-05](../tasks/P6-05.md) implements the declared weighted sum, with the frozen-fixture comparison. Rank joins stays on the `physical` channel. P6's official exit criteria are met.

**Non-goals.** Creating joins from language scores. Training on scholarly restoration.

**Blocked by.** Nothing further from [Q-SCI-05](ALGORITHM.md#q-sci-05) or [Q-SCI-09](ALGORITHM.md#q-sci-09). [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block this exit.

Ticket [P6-01](../tasks/P6-01.md) is Done. It writes the two approved decisions and accepts ADR-0009 option 2. Ticket [P6-02](../tasks/P6-02.md) is Done. It implements the `language` channel. Ticket [P6-03](../tasks/P6-03.md) is Done. It reports language-score quality on fixture `synthetic_language_quality` version `1`. Ticket [P6-04](../tasks/P6-04.md) is Done. It propagates calibration uncertainty into `physical` scores. Ticket [P6-05](../tasks/P6-05.md) is Done. It implements `declared_weighted_sum` version `1`. Rank joins stays on the `physical` channel. P6's official exit criteria are met.

## P7

**Goal.** Provide the Qt validation UI on the same use cases as the CLI.

**Exit criteria.** Detection, search, and HTR run off the UI thread. Every reading shows text status and epistemic class. Validation does not delete alternatives. Rank 1 is labeled as a hypothesis.

**Pilot-05.** [PILOT-05](../tasks/PILOT-05.md) and [ADR-0015](adr/0015-thin-review-window.md) ship a thin window for ranked joins on a synthetic pool. Rank 1 is labeled a hypothesis. A decision does not delete alternatives. Rank runs on a Qt thread. That slice does not meet the exit criteria above on its own. That slice does not include readings, assemblies, HTR, a worker process, or canvas editing. `prw project` warns when a project path, or a passed export or model-cache path, is under a known sync root. The review window does not open a project. The workbench File menu does. There is no role field. The first desktop target is macOS, Linux, and Windows. CI runs the checks on macOS and Ubuntu, and runs the same checks on Windows without failing the workflow. Packaging is not done. The pool those flags load when the list has join hypotheses is [pilot-multi-fragment-pool.md](pilot-multi-fragment-pool.md) ([PILOT-06](../tasks/PILOT-06.md)). [PILOT-07](../tasks/PILOT-07.md) drives that window from verify-prw on the offscreen platform and adds the one-command sample. With the scale pair omitted the window lists a pixel-space top-N short list (frame `source_pixels`, `length_unit` `px`, calibration absent) as on the 2 December 1999.137 rank, without inventing a millimetre scale ([ADR-0016](adr/0016-pixel-space-review-list.md)).

**Non-goals.** Cloud collaboration and automatic publication.

**Blocked by.** Nothing further from [Q-ENG-01](ARCHITECTURE.md#q-eng-01), [Q-ENG-06](ARCHITECTURE.md#q-eng-06), [Q-PRD-01](PRD.md#q-prd-01), [Q-PRD-06](PRD.md#q-prd-06), [Q-PRD-09](PRD.md#q-prd-09), or [Q-PRI-01](SECURITY_AND_PRIVACY.md#q-pri-01). Those questions are closed. [ADR-0007](adr/0007-project-persistence.md) accepts the project format. Schema version 3 is the current store. Schema version 1 opens through `migrate_1_to_2` and `migrate_2_to_3`. Schema version 2 opens through `migrate_2_to_3`. `prw rank --project` writes that rank, its envelope, and its validation decisions. A canvas move writes a new human assembly hypothesis and leaves the earlier row. Packaging is not done. The workbench default executor stays the Qt thread. `--executor process` runs `python -m prw.worker`. The sync-folder warning runs on `prw sync-check` and on `prw project`. P7's official exit criteria are met. Detection, search, and HTR run off the UI thread. Every reading shows text status and epistemic class. Validation does not delete alternatives. Rank 1 is labeled as a hypothesis. [Q-SCI-15](EVALUATION.md#q-sci-15) still blocks an accuracy claim on a real manuscript. P6 is Done. P8 is Done. The labeling residual [R-11](RISK_REGISTER.md#r-11) stays open while the default executor stays `thread`. [R-01](RISK_REGISTER.md#r-01) and [R-15](RISK_REGISTER.md#r-15) stay open as residual labeling risks.

## P8

**Goal.** Export a scholarly bundle.

**Exit criteria.** The bundle contains hashes, hypothesis labels, epistemic class, and text status. The scholar can see what left the machine. Operator names follow the closed export rule.

**Non-goals.** Publishing an edition. The editorial convention is already Leiden-style markers, with the marker text filled at export time.

**Blocked by.** Nothing further from [Q-PRI-02](SECURITY_AND_PRIVACY.md#q-pri-02) or [Q-PRI-03](SECURITY_AND_PRIVACY.md#q-pri-03). Those questions are closed by [ADR-0021](adr/0021-export-omits-actor-strings.md) and [ADR-0022](adr/0022-free-text-restriction-note.md). Exports omit actor strings by default, with an opt-in switch to include them. A project may store a free-text restriction note that every export displays. The note does not block export. The note is stored as an append-only row on the project. [Q-SCI-13](DATA_MODEL.md#q-sci-13) stays open for storing the gap-kind distinction. [ADR-0023](adr/0023-unlabeled-gap-markers.md) lifts the P8 block on emitting lacunae as a distinct label for unlabeled markers only. [ADR-0024](adr/0024-restoration-authoring-out-of-p8-v1.md) records that scholarly restoration authoring is out of P8 v1. [Q-SCI-15](EVALUATION.md#q-sci-15) still blocks any claim that the export is historically correct. The permitted-corpus rule in that question is decided: published images stored outside Git under a named license and cited by hash. That rule does not lift this block. The license review for the three named sources is [pilot-public-corpus.md](pilot-public-corpus.md). Operator steps for one file are [pilot-import-path.md](pilot-import-path.md). One worked file is [pilot-first-run.md](pilot-first-run.md). Those notes leave this block in place. Export types are [ADR-0012](adr/0012-export-types.md). `prw export` writes a metadata-only bundle labeled non-auditable, or an audit bundle with master bytes. `prw export-verify` recomputes every hash recorded in that bundle. The workbench Export dialog calls the same use case and stays off the default launch. The dry run and the write both list every file, byte count, and hash. Exported join rows keep epistemic class `hypothesis`. Exported grapheme rows keep epistemic class and text status. Validation decisions stay separate records. Actor strings are omitted unless `--include-actor-strings` is set. Every join is a hypothesis. Rank 1 is not a mate. P8's official exit criteria are met. Scholarly restoration authoring stays out of P8 v1.
