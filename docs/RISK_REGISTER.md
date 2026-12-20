# Risk register

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)

Each entry stays open while its residual status says open. Some controls are already in the tree. Residual risk stays until that entry's control is checked. P7's official exit criteria are met. P6 is Done. P8's official exit criteria are met.

## R-01

- **Class.** Product and integrity
- **What can go wrong.** The UI or an export collapses an HTR reading or a join into "the text" or "the reconstruction".
- **Consequence.** A scholar or a later reader treats a hypothesis as the original.
- **Current mitigation.** [ADR-0003](adr/0003-evidence-classes-and-ranked-hypotheses.md), FR-2 and FR-4 in the [PRD](PRD.md), and forbidden field names in the [data model](DATA_MODEL.md#forbidden-fields).
- **Residual status.** The workbench labels each join as a hypothesis and shows a reading's class beside its text status. Rank 1 is not a mate. Export keeps each join as a hypothesis, a reading's class, and each grapheme's text status. Open. A later reader can still collapse those labels.

## R-02

- **Class.** Scientific
- **What can go wrong.** Scale error propagates into millimetre placements.
- **Consequence.** Joins and assemblies look precise while the millimetre frame is shifted.
- **Current mitigation.** The [scan protocol](SCAN_PROTOCOL.md) requires scale evidence before millimetre claims. The algorithm contract withholds millimetre poses when calibration is missing. Scale error is a separate metric in [EVALUATION.md](EVALUATION.md).
- **Residual status.** Open. The calibration target and the error bound are [Q-SCI-10](SCAN_PROTOCOL.md#q-sci-10).

## R-03

- **Class.** Scientific
- **What can go wrong.** Fused scores hide a contradiction between geometry and language.
- **Consequence.** A sort key prefers a reading that the edges do not support, or hides a sound join with a weak language score.
- **Current mitigation.** [ADR-0009](adr/0009-separate-score-channels.md) is accepted as option 2. `physical`, `htr`, and `language` stay stored separately. [P6-05](../tasks/P6-05.md) implements `declared_weighted_sum` version `1` with `weight_physical` `1.0` and `weight_language` `0.25`. The fused value is a presentation sort key. Rank joins stays on the `physical` channel.
- **Residual status.** Open. A fused key can still hide a contradiction between geometry and language. Rank joins stays on the `physical` channel.

## R-04

- **Class.** Scientific
- **What can go wrong.** Rigid math is applied to shrunken or cockled parchment.
- **Consequence.** A true contact is rejected, or a wrong contact is forced closed.
- **Current mitigation.** [ADR-0008](adr/0008-rigid-rectangular-page.md) is proposed only. Shrinkage and cockling are [Q-SCI-03](ALGORITHM.md#q-sci-03) and [Q-SCI-20](ALGORITHM.md#q-sci-20).
- **Residual status.** Open.

## R-05

- **Class.** Scientific
- **What can go wrong.** Bleed-through is read as text on the wrong face.
- **Consequence.** `ocr_inferred` graphemes record the opposite face as if it were ink on this face.
- **Current mitigation.** The algorithm contract names bleed-through as a known failure mode. Representation is [Q-SCI-06](DATA_MODEL.md#q-sci-06).
- **Residual status.** Open.

## R-06

- **Class.** Scientific
- **What can go wrong.** Fragments from more than one leaf enter one assembly unnoticed.
- **Consequence.** A high-ranked assembly mixes pieces that never shared a page.
- **Current mitigation.** Assemblies are hypotheses. The failure mode is named in [ALGORITHM.md](ALGORITHM.md#known-failure-modes). Project shape is [Q-PRD-02](PRD.md#q-prd-02).
- **Residual status.** Open. No automatic leaf-identity test is specified.

## R-07

- **Class.** Scientific and integrity
- **What can go wrong.** Supplied letters leak into language scoring.
- **Consequence.** Editorial restoration reinforces itself through the `language` channel.
- **Current mitigation.** [Q-SCI-05](ALGORITHM.md#q-sci-05) is closed by [P6-01](../tasks/P6-01.md). [P6-02](../tasks/P6-02.md) implements `admitted_reading_language` version `1`. Supplied letters enter a score only with an explicit label and a recorded treatment, and only when eligible graphemes are already present. A test refuses a missing label or treatment. Training on scholarly restoration stays forbidden.
- **Residual status.** Open for any later path that scores supplied letters without copying the label and the treatment into the parameter blob. The current scorer copies both. Labeled supplied letters still enter an admitted score, which is the accepted policy.

## R-08

- **Class.** Privacy and engineering
- **What can go wrong.** HTR weights are licensed incompatibly, or the runtime calls the network.
- **Consequence.** Redistribution violates a license, or unpublished context leaves the machine.
- **Current mitigation.** [ADR-0010](adr/0010-local-greek-htr-runtime.md) is accepted. The runtime is Kraken >= 7.1.0. The weights are PP-OCRv6 medium, file `medium.safetensors`, Apache-2.0, read from a local path. `recognize` does not download them. [ADR-0019](adr/0019-htr-weight-fetch.md) approves one user-initiated HTTPS GET of that file from `zenodo.org`. The fetch command is `prw model fetch`. The SHA-256 pin is `15313b51ace64cbfa81f8f6ef25ad64f04e5a6fb7f7823e67b107527bc081ac9`. CI and tests do not fetch. [Q-SCI-14](ALGORITHM.md#q-sci-14) and [Q-ENG-03](ARCHITECTURE.md#q-eng-03) are closed. The default install does not depend on Kraken, and the weight file is not in Git.
- **Residual status.** Open. An implicit fetch, a fetch from another host, or a pin committed before Andu confirms the SHA-256 against Zenodo MD5 `e3411a453ce3b9e9efae3f8631d85762` would break the approval. Dropping the Apache-2.0 notices would too. Private training datasets named on the model card are not redistributable.

## R-09

- **Class.** Privacy
- **What can go wrong.** A real scan is committed or loaded into agent context.
- **Consequence.** Unpublished images enter Git history or a transcript.
- **Current mitigation.** [`.gitignore`](../.gitignore) and the forbidden-path rule in [AGENTS.md](../AGENTS.md).
- **Residual status.** Open. Ignore rules do not stop a forced add or an out-of-band copy.

## R-10

- **Class.** Engineering
- **What can go wrong.** A run draws random numbers and does not record the seed.
- **Consequence.** A ranked list cannot be tied back to source hashes and parameters.
- **Current mitigation.** A deterministic algorithm omits `random_seed` and records that absence in the reproducibility key. An algorithm that uses randomness must store the seed. Calling an unseeded random generator is a defect. [ADR-0004](adr/0004-immutable-sources-and-provenance.md).
- **Residual status.** `prw rank --project` writes the rank envelope into the project. A rank without `--project` stays in memory. Open for every path that still keeps the envelope only in memory. The project format is accepted by [ADR-0007](adr/0007-project-persistence.md), which closes [Q-ENG-01](ARCHITECTURE.md#q-eng-01). Schema version 3 is the current store. Schema version 1 opens through `migrate_1_to_2` and `migrate_2_to_3`. Schema version 2 opens through `migrate_2_to_3`.

## R-11

- **Class.** Engineering
- **What can go wrong.** Expensive work blocks the Qt thread.
- **Consequence.** The UI stalls during detection, search, or HTR.
- **Current mitigation.** [ADR-0005](adr/0005-qt-shell-and-headless-core.md) and FR-5. [Q-ENG-06](ARCHITECTURE.md#q-eng-06) is closed: the workbench can run rank, assemble, and recognize in `python -m prw.worker`. The review window still runs rank on a Qt thread. The workbench default executor stays `thread`, a Qt worker thread, not the UI thread.
- **Residual status.** Open while that default stays `thread`. The process runs only when the operator passes `--executor process`.

## R-12

- **Class.** Integrity
- **What can go wrong.** A schema or evidence-semantics change lands without a migration and a review.
- **Consequence.** Old projects become unreadable, or a status silently changes meaning.
- **Current mitigation.** Agent rules 12 and 14. A stored project uses `schema_version: 3`. Schema version 1 opens through `migrate_1_to_2` and `migrate_2_to_3`. Schema version 2 opens through `migrate_2_to_3`. Open questions that would change semantics stay indexed until an ADR closes them.
- **Residual status.** Open as a process risk on every later change.

## R-13

- **Class.** Integrity
- **What can go wrong.** Benchmark ground truth is adjusted to make a change look better.
- **Consequence.** Reported improvement is not comparable to the previous record.
- **Current mitigation.** [EVALUATION.md](EVALUATION.md) freezes `BenchmarkLabel` rows before scoring and requires a local comparison under `benchmarks/` on the same fixture. Those labels stay outside the project evidence database. Agent rule 11 forbids altering them to pass checks.
- **Residual status.** Open as a process risk. Join recall, placement error, and character error exist. A later edit can still retune labels.

## R-14

- **Class.** Product and scientific
- **What can go wrong.** Top-N contains near-duplicates, so the scholar never sees a real alternative.
- **Consequence.** The ranked list looks diverse and is not.
- **Current mitigation.** No diversity filter runs until [Q-SCI-08](ALGORITHM.md#q-sci-08) defines distinctness. The risk is named so a later filter is predeclared rather than tuned on results.
- **Residual status.** Open.

## R-15

- **Class.** Integrity
- **What can go wrong.** `human_validated` is mistaken for observed fact.
- **Consequence.** An accepted HTR reading or an accepted join is quoted as what the parchment shows.
- **Current mitigation.** The [data model](DATA_MODEL.md#text-status-and-epistemic-class) keeps validation as a decision and keeps the underlying text status and epistemic class.
- **Residual status.** The readings dock shows a validation word beside the class and the text status. Export writes the validation decision and keeps the class and the text status. Open. An accepted reading can still be quoted as what the parchment shows.
