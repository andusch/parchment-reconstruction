# Product requirements

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)
- Open-question index: [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md)

These requirements describe the product. The P0 exit was the documentation set. The tree now contains `src/` and the CLI named in [USAGE.md](USAGE.md). The current commands run through the `language` channel, and the Qt shells are `prw-review` and `prw-workbench`. That software is not the later end-state in the workflow below.

## Problem

Fragmented parchment preserves disconnected pieces of an approximately rectangular writing support and of the text written on it. A scholar needs ranked physical and textual hypotheses, with observed measurements, interpretations, and editorial restoration kept distinct. The workbench exists to present those hypotheses for human validation.

## Users

Three jobs appear in the workflow. Scholar, imaging operator, and benchmark operator are jobs, not stored roles. v1 has no role field ([Q-PRD-01](#q-prd-01)). Q-PRD-01 stays closed. The actor string `local-operator` is not a role and stays.

- **Scholar.** Compares joins, assemblies, and readings, and records validation decisions. May also author scholarly restoration.
- **Imaging operator.** Captures fragments under the [scan protocol](SCAN_PROTOCOL.md) and imports the files.
- **Benchmark operator.** Runs the headless pipeline on synthetic fixtures and publishes a comparison against the previous benchmark record. See [EVALUATION.md](EVALUATION.md).

## Jobs

- Import local scans and confirm that each source file still matches its recorded checksum.
- Inspect ranked join, assembly, and reading hypotheses, one type and one score channel at a time. Fragments are listed by identification status, not by rank.
- Record accept, reject, or defer on a hypothesis while every alternative remains available.
- Edit a working canvas. Each move is a new placement revision that cites the earlier placement ([Q-PRD-09](#q-prd-09), [ADR-0017](adr/0017-canvas-placement-revisions.md)). The earlier placement stays. [ADR-0006](adr/0006-append-only-hypotheses.md) stays in force. In-place overwrite of a stored pose is not the rule.
- Author scholarly restoration that cites the hypotheses it prefers.
- Export an auditable bundle that preserves epistemic class, text status, hashes, and hypothesis labels.

## In-scope workflow

Each step names the epistemic class of what it produces. Classes are defined in the [glossary](DATA_MODEL.md#glossary).

1. **Import.** The operator selects a local folder of lossless TIFF files. Ingest copies the bytes into `originals/` and records the checksum. Those copied bytes are the authoritative source. The pixels and the checksum are observed evidence.
2. **Checksum verification.** A mismatch is an `IntegrityFailure`. It stops use of that file as evidence and does not enter the evidence pool.
3. **Fragment detection.** An outline revision is `interpretation` with `producer: machine`. A later human correction is a new `FragmentOutlineRevision` in class `interpretation` with `producer: human` ([ADR-0013](adr/0013-human-outline-correction.md)).
4. **Text detection.** A `TextLineHypothesis` is `interpretation`: a baseline polyline and a region in `fragment_local_mm`. Order is a separate `TextLineOrder`, a ranked list of alternative sequences. A line has no single order index.
5. **Ranked joins.** Each pairwise join candidate is `hypothesis`, with a `physical` score channel. Rank is inside joins only. Matching admits `catalogued` and `confirmed` fragments by default. A machine rejection appends a `StatusEvent` of `rejected` when the candidate is created. The join row is not rewritten. A human rejection is a `ValidationDecision` that appends `rejected-via-ValidationDecision`.
6. **Top-N page assemblies.** Each assembly is `hypothesis` in the one shared project page frame. It records `unplaced_fragment_ids` for fragments in the search that it did not place, and `join_ids` for the joins it contains. Page geometry follows [ADR-0008](adr/0008-rigid-rectangular-page.md), which is proposed.
7. **Ancient Greek HTR.** Readings are `interpretation` with `producer: machine`. Stored text status is `ocr_inferred`. Stored text is Unicode NFC.
8. **Language scoring.** The `language` score channel annotates hypotheses the physical search already admitted. A `ScreeningEvent` records each gate outcome. The score's class is not a new reading.
9. **Human validation.** A validation decision is a decision record. It points at a hypothesis and leaves competitors in place. Accepting an assembly is blocked when any contained join is rejected. Rejecting a join marks every assembly that contains it `contested`.
10. **Scholarly restoration.** Supplied text lives on the restoration, in class `hypothesis`, with no algorithm run. It references gap regions and existing grapheme ids. The editorial convention is Leiden-style markers. The convention name is stored now, and the marker text is filled at export time. Citations name only hypotheses that are not rejected and not contested.
11. **Export.** The bundle is either an audit export or a metadata-only export, as [ADR-0012](adr/0012-export-types.md) defines. It copies the classes, statuses, hashes, and labels above. It does not collapse them into one transcription. It states whether it contains every hypothesis or a top-N cut of one type and one channel.

## Export

Step 11 of the workflow writes one of the two bundles in [ADR-0012](adr/0012-export-types.md).

## Functional requirements

- **FR-1.** Import a local folder and refuse to treat a failed checksum as usable evidence.
- **FR-2.** Show join, assembly, and reading hypotheses as ranked alternatives inside one type and one channel. Do not rank fragments. Do not show a cross-type total order.
- **FR-3.** Record validation decisions without deleting competing hypotheses. Accepting an assembly is blocked when any contained join is rejected. Rejecting a join marks every containing assembly `contested`. A scholarly restoration cites only hypotheses that are not rejected and not contested.
- **FR-4.** Display text status and epistemic class on every reading.
- **FR-5.** Run detection, search, and HTR off the UI thread, and through the same use cases as the CLI.
- **FR-6.** Export either an audit bundle, with master bytes or rendered composites and recomputable hashes, or a metadata-only bundle labeled non-auditable. Both state hypothesis coverage.

## Non-functional requirements

- **NFR-1.** Default operation is local. A network or cloud call requires explicit implementation approval. See [ADR-0001](adr/0001-local-only-processing.md). The one exception is the fetch approved by [ADR-0019](adr/0019-htr-weight-fetch.md): a user-initiated HTTPS GET of the pinned weight file. The fetch command is `prw model fetch`. CI and tests do not run it.
- **NFR-2.** Every derived artifact carries the provenance envelope defined in the [data model](DATA_MODEL.md#provenanceenvelope).
- **NFR-3.** Measurements name one of the three coordinate frames. See [ADR-0002](adr/0002-three-coordinate-frames.md).
- **NFR-4.** Core use cases run headlessly. The Qt shell calls those use cases. See [ADR-0005](adr/0005-qt-shell-and-headless-core.md).
- **NFR-5.** A new runtime dependency is documented with its reason and license before it is added.
- **NFR-6.** The first desktop target is macOS, Linux, and Windows ([Q-PRD-06](#q-prd-06)). CI runs ruff, mypy, pytest, and an offscreen workbench smoke on macOS and Ubuntu. Ubuntu installs `libegl1` so the Qt offscreen plugin can load `libEGL.so.1`. Windows runs the same steps, and a failure there does not fail the workflow. Packaging is not done.

## Non-goals

The first product does not claim a recovered original, host cloud collaboration, or publish an edition by itself. Non-Greek HTR, rolls, 3D geometry, and multispectral capture are outside the first product. Multispectral capture is [Q-SCI-18](SCAN_PROTOCOL.md#q-sci-18). Rolls and irregular sheets are [Q-SCI-01](ALGORITHM.md#q-sci-01).

The checkout's software is checksum verification, coordinate frames, provenance envelopes, synthetic fixtures, segmentation, outline agreement, chord edges, pairwise join ranking, join recall, assembly search, assembly rank, placement error, end-to-end join presence, a thin window that lists ranked joins, line recognition on an operator-supplied image when the optional `htr` group and a local `medium.safetensors` are present, a synthetic-fixture character-error report, the `language` channel from [P6-02](../tasks/P6-02.md), the language-score quality report from [P6-03](../tasks/P6-03.md), calibration-uncertainty propagation into `physical` scores from [P6-04](../tasks/P6-04.md), and the declared weighted sum from [P6-05](../tasks/P6-05.md). The workbench lists readings and assemblies, records a canvas move as a new hypothesis, and can open a project. `prw decide` records a validation decision. `prw export` writes a scholarly bundle. Packaging for macOS, Linux, and Windows, and a CLI command that writes a human outline stay later. Rank joins stays on the `physical` channel. P7's official exit criteria are met. P8's official exit criteria are met. [Q-SCI-16](EVALUATION.md#q-sci-16) is closed. [P5-04](../tasks/P5-04.md) reports character error rate on a frozen synthetic line fixture. The scored total is edit distance 1 over reference length 22. That number does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. FR-1 through FR-6 remain the full workflow above. The bundle keeps hashes, hypothesis labels, epistemic class, and text status.

## Success criteria

P0 succeeded when the documents in the [roadmap](ROADMAP.md#p0) exist, question IDs match across documents, and ADR statuses are explicit. The application tree now exists. The later product succeeds when a scholar can complete the workflow above on local files, every displayed reading shows text status and epistemic class, and an export lets a reviewer recompute the recorded checksums and see the hypothesis labels. Numeric accuracy targets belong to [EVALUATION.md](EVALUATION.md) and stay unmet until the named benchmarks exist.

## Working assumptions

These assumptions keep the documents coherent. An open item stays labeled until its question is closed.

- A project is a fragment pool plus one or more hypothesized pages. Multi-manuscript collections are outside the first product. Retires with [Q-PRD-02](#q-prd-02).
- Recto and verso are both captured when both faces exist. How they constrain assembly is undecided. Related: [Q-PRD-03](#q-prd-03).
- The first geometric discussion assumes an approximately rectangular leaf and rigid placements. See [ADR-0008](adr/0008-rigid-rectangular-page.md).
- Physical, HTR, and language scores stay stored as separate channels. The accepted default sort is a declared weighted sum in the parameter blob. [ADR-0009](adr/0009-separate-score-channels.md) is accepted as option 2. [P6-05](../tasks/P6-05.md) implements that sum as a presentation sort key. Rank joins stays on the `physical` channel.

## Open questions

The index restates these entries and does not close them.

### Q-PRD-01

Are scholar, imaging operator, and benchmark operator separate roles in v1, or one operator?

Closed on 9 December 2026 (Asia/Hong_Kong). Andu decided. No ADR: the decision does not touch evidence semantics, project format, a public API, or privacy policy. There is no role field to add or remove. The actor string already stored is not a role. No role field at all. Scholar, imaging operator, and benchmark operator are jobs one person may do. They are not stored roles. The actor string `local-operator` is not a role and stays. This close-out does not remove it from code and does not add a role field. The workbench status bar shows `local-operator` and that window's session id.

- Blocks: nothing further for roles. Role-specific UI is not a P7 requirement. Export rules for operator names are [ADR-0021](adr/0021-export-omits-actor-strings.md), which closes [Q-PRI-02](SECURITY_AND_PRIVACY.md#q-pri-02).

### Q-PRD-02

Is a project one leaf, one manuscript, or a pool with many hypothesized pages?

The choice fixes the manifest, the fragment pool, and what an assembly is allowed to contain.

- Options: one leaf; one manuscript with many leaves; a pool of fragments and many hypothesized pages, which is the working assumption; a multi-manuscript collection.
- Blocks: closing the project-shape decision. P1 may follow the working assumption only while this question stays open and the assumption stays labeled.

### Q-PRD-03

Do recto and verso constrain the first assembly model?

Face identity changes which outlines may meet and which readings may be scored together.

- Options: capture both faces and ignore face in assembly; capture both faces and forbid joins across opposite faces; model a leaf as a front-and-back pair.
- Blocks: face constraints in P4. Capture of both faces can proceed under the scan protocol.

### Q-PRD-04

Are multi-fragment group scans a supported ingest mode?

Group scans change detection, scale confidence, and the acceptance checklist.

- Options: one fragment per frame only; group scans allowed, recorded as `group_scan` on the source image, and not treated as metrologically equivalent; group scans treated as equivalent to one-fragment frames.
- Blocks: P1 ingest rules for group scans. The provisional protocol flags group scans and does not treat them as metrologically equivalent.

### Q-PRD-05

Which export is required for a scholarly handoff?

Closed by [ADR-0012](adr/0012-export-types.md). An audit export carries master bytes or rendered composites and recomputable hashes. A metadata-only export is labeled non-auditable. Both state whether they contain every hypothesis or a top-N cut of one type and one channel. Leiden-style markers are the editorial convention; the marker text is filled at export time.

- Blocks: nothing further for the export type. [Q-PRI-02](SECURITY_AND_PRIVACY.md#q-pri-02) is closed by [ADR-0021](adr/0021-export-omits-actor-strings.md). [Q-PRI-03](SECURITY_AND_PRIVACY.md#q-pri-03) is closed by [ADR-0022](adr/0022-free-text-restriction-note.md). P8's official exit criteria are met. `prw export` writes a metadata-only bundle labeled non-auditable, or an audit bundle with master bytes.

### Q-PRD-06

Is macOS the only first desktop target?

Closed on 9 December 2026 (Asia/Hong_Kong). Andu decided. No ADR: the decision does not touch evidence semantics, project format, a public API, or privacy policy. It is a target claim for the first desktop. [ADR-0005](adr/0005-qt-shell-and-headless-core.md) chooses the toolkit. The first desktop target is macOS, Linux, and Windows. CI runs the checks on macOS and Ubuntu, installs `libegl1` on Ubuntu, and runs the same checks on Windows. A Windows failure does not fail the workflow. Packaging is not done.

- Blocks: nothing further for the target claim. Packaging work remains. This close-out does not mark packaging done.

### Q-PRD-07

What fragment count and page count must a project handle?

Search cost and UI density depend on the bound.

- Options: tens of fragments and one page; low hundreds of fragments and a handful of pages; a larger bound stated with a number before P3.
- Blocks: performance targets for P3 and P4. No capacity number is stated.

### Q-PRD-08

Is a corrected machine outline observed evidence?

Closed by [ADR-0013](adr/0013-human-outline-correction.md). A human correction is a new `FragmentOutlineRevision` in class `interpretation` with `producer: human`. `run_id` is null. `operator_id` and `session_id` are set. There is no machine envelope. `supersedes_id` cites the machine revision, which stays. Source bytes stay. The correction is not a `FragmentExtent`. Acceptance does not re-type the machine outline. The row is not benchmark ground truth.

- Blocks: nothing for the evidence class of the correction. An accuracy claim against human outlines stays blocked by [Q-SCI-17](EVALUATION.md#q-sci-17).

### Q-PRD-09

Is a working reconstruction a named selection, or only a set of validation decisions?

Closed by [ADR-0017](adr/0017-canvas-placement-revisions.md). Andu decided on 9 December 2026 (Asia/Hong_Kong). The canvas can be edited. Each move is a new revision that cites the earlier placement. The earlier placement stays. [ADR-0006](adr/0006-append-only-hypotheses.md) stays in force. That ADR rejected mutable hypothesis rows that replace the polygon or the pose in place. This decision is that clarification. It is not the option wording "a mutable canvas that edits placements in place" standing alone. In-place overwrite of a stored pose is not adopted. Epistemic class of a placement stays `hypothesis`. This close-out does not implement the canvas and does not add a project-format field. [Q-ENG-01](ARCHITECTURE.md#q-eng-01) was still open on this date. [ADR-0007](adr/0007-project-persistence.md) later closes it.

- Blocks: nothing further for the working-reconstruction rule. The workbench records a canvas move as a new assembly hypothesis. Pilot-05 still records validation decisions only and does not edit a placement.

### Q-PRD-10

Are ruling, pricking, and hair/flesh side in the first product?

These physical features can constrain joins. They also widen capture and the data model.

- Options: out of the first product; recorded as optional observations and unused by search; used as additional `physical` features.
- Blocks: feature work in P2 and P3. The first algorithm contract does not require them. Hair/flesh side as a join constraint is also [Q-SCI-19](ALGORITHM.md#q-sci-19).
