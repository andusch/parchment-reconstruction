# Open questions

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)

This index lists every question that is still open, and it records questions that have been closed. The owning document holds the same decision or the same options; if the two diverge, the owning document is the one to amend in the same change as this index.

Closing a question that touches evidence semantics, project format, public API, or privacy policy requires an ADR and an explicit decision. Questions without that decision stay open.

Renaming the stored status `ocr_inferred` to `htr_inferred` is an evidence-semantics change. It has no separate ID. It stays forbidden until an explicit decision, as stated in the [data model](DATA_MODEL.md#text-status-and-epistemic-class).

## Product

### Q-PRD-01

- **Status.** Closed on 9 December 2026 (Asia/Hong_Kong). Andu decided. No ADR: the decision does not touch evidence semantics, project format, a public API, or privacy policy. There is no role field to add or remove. The actor string already stored is not a role.
- **Owning document.** [PRD.md](PRD.md#q-prd-01)
- **Question.** Are scholar, imaging operator, and benchmark operator separate roles in v1, or one operator?
- **Decision.** No role field at all. Scholar, imaging operator, and benchmark operator are jobs one person may do. They are not stored roles. The actor string `local-operator` is not a role and stays. This close-out does not remove it from code and does not add a role field. The workbench status bar shows `local-operator` and that window's session id.
- **Blocks.** Nothing further for roles. Role-specific UI is not a P7 requirement. Export rules for operator names are [ADR-0021](adr/0021-export-omits-actor-strings.md), which closes [Q-PRI-02](SECURITY_AND_PRIVACY.md#q-pri-02).

### Q-PRD-02

- **Owning document.** [PRD.md](PRD.md#q-prd-02)
- **Question.** Is a project one leaf, one manuscript, or a pool with many hypothesized pages?
- **Why it matters.** The choice fixes the manifest, the fragment pool, and what an assembly is allowed to contain.
- **Options.** One leaf; one manuscript with many leaves; a pool of fragments and many hypothesized pages, which is the working assumption; a multi-manuscript collection.
- **Blocks.** Closing the project-shape decision. P1 may follow the working assumption only while this question stays open and the assumption stays labeled.

### Q-PRD-03

- **Owning document.** [PRD.md](PRD.md#q-prd-03)
- **Question.** Do recto and verso constrain the first assembly model?
- **Why it matters.** Face identity changes which outlines may meet and which readings may be scored together.
- **Options.** Capture both faces and ignore face in assembly; capture both faces and forbid joins across opposite faces; model a leaf as a front-and-back pair.
- **Blocks.** Face constraints in P4. Capture of both faces can proceed under the scan protocol.

### Q-PRD-04

- **Owning document.** [PRD.md](PRD.md#q-prd-04)
- **Question.** Are multi-fragment group scans a supported ingest mode?
- **Why it matters.** Group scans change detection, scale confidence, and the acceptance checklist.
- **Options.** One fragment per frame only; group scans allowed, recorded as `group_scan` on the source image, and not treated as metrologically equivalent; group scans treated as equivalent to one-fragment frames.
- **Blocks.** P1 ingest rules for group scans. The provisional protocol flags group scans and does not treat them as metrologically equivalent.

### Q-PRD-05

- **Status.** Closed by [ADR-0012](adr/0012-export-types.md).
- **Owning document.** [PRD.md](PRD.md#q-prd-05)
- **Decision.** An audit export includes master bytes or rendered composites and recomputable hashes. A metadata-only export is labeled non-auditable. Both state whether they contain every hypothesis or a top-N cut of one type and one channel. Leiden-style markers are the editorial convention. The marker text is filled at export time.
- **Blocks.** Nothing further for the export type. [Q-PRI-02](SECURITY_AND_PRIVACY.md#q-pri-02) is closed by [ADR-0021](adr/0021-export-omits-actor-strings.md). [Q-PRI-03](SECURITY_AND_PRIVACY.md#q-pri-03) is closed by [ADR-0022](adr/0022-free-text-restriction-note.md). P8's official exit criteria are met. `prw export` writes a metadata-only bundle labeled non-auditable, or an audit bundle with master bytes.

### Q-PRD-06

- **Status.** Closed on 9 December 2026 (Asia/Hong_Kong). Andu decided. No ADR: the decision does not touch evidence semantics, project format, a public API, or privacy policy. It is a target claim for the first desktop. [ADR-0005](adr/0005-qt-shell-and-headless-core.md) chooses the toolkit.
- **Owning document.** [PRD.md](PRD.md#q-prd-06)
- **Question.** Is macOS the only first desktop target?
- **Decision.** The first desktop target is macOS, Linux, and Windows. CI runs the checks on macOS and Ubuntu, installs `libegl1` on Ubuntu, and runs the same checks on Windows. A Windows failure does not fail the workflow. Packaging is not done.
- **Blocks.** Nothing further for the target claim. Packaging work remains. This close-out does not mark packaging done.

### Q-PRD-07

- **Owning document.** [PRD.md](PRD.md#q-prd-07)
- **Question.** What fragment count and page count must a project handle?
- **Why it matters.** Search cost and UI density depend on the bound.
- **Options.** Tens of fragments and one page; low hundreds of fragments and a handful of pages; a larger bound stated with a number before P3.
- **Blocks.** Performance targets for P3 and P4. No capacity number is stated.

### Q-PRD-08

- **Status.** Closed by [ADR-0013](adr/0013-human-outline-correction.md).
- **Owning document.** [PRD.md](PRD.md#q-prd-08)
- **Decision.** A human correction of a machine outline is a new `FragmentOutlineRevision` in class `interpretation` with `producer: human`. `run_id` is null. `operator_id` and `session_id` are set. There is no machine envelope. `supersedes_id` cites the machine revision, which stays. Source bytes stay. The correction is not a `FragmentExtent`. Acceptance does not re-type the machine outline. The row is not benchmark ground truth.
- **Blocks.** Nothing for the evidence class of the correction. [P2-06](../tasks/P2-06.md) may store that row. An accuracy claim against human outlines stays blocked by [Q-SCI-17](EVALUATION.md#q-sci-17).

### Q-PRD-09

- **Status.** Closed by [ADR-0017](adr/0017-canvas-placement-revisions.md). Andu decided on 9 December 2026 (Asia/Hong_Kong).
- **Owning document.** [PRD.md](PRD.md#q-prd-09)
- **Question.** Is a working reconstruction a named selection, or only a set of validation decisions?
- **Decision.** The canvas can be edited. Each move is a new revision that cites the earlier placement. The earlier placement stays. [ADR-0006](adr/0006-append-only-hypotheses.md) stays in force. That ADR rejected mutable hypothesis rows that replace the polygon or the pose in place. This decision is that clarification. It is not the option wording "a mutable canvas that edits placements in place" standing alone. In-place overwrite of a stored pose is not adopted. Epistemic class of a placement stays `hypothesis`. This close-out does not implement the canvas and does not add a project-format field. [Q-ENG-01](ARCHITECTURE.md#q-eng-01) was still open on this date. [ADR-0007](adr/0007-project-persistence.md) later closes it.
- **Blocks.** Nothing further for the working-reconstruction rule. The workbench records a canvas move as a new assembly hypothesis. Pilot-05 still records validation decisions only and does not edit a placement.

### Q-PRD-10

- **Owning document.** [PRD.md](PRD.md#q-prd-10)
- **Question.** Are ruling, pricking, and hair/flesh side in the first product?
- **Why it matters.** These physical features can constrain joins. They also widen capture and the data model.
- **Options.** Out of the first product; recorded as optional observations and unused by search; used as additional `physical` features.
- **Blocks.** Feature work in P2 and P3. The first algorithm contract does not require them. Hair/flesh side as a join constraint is also [Q-SCI-19](ALGORITHM.md#q-sci-19).

## Scientific

### Q-SCI-01

- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-01)
- **Question.** Codex leaves only, or also rolls and irregular sheets?
- **Why it matters.** The page frame is a rectangle in [ADR-0008](adr/0008-rigid-rectangular-page.md). A roll or a badly irregular sheet does not fit that frame.
- **Options.** Rectangular leaves only, which is the working assumption of the first geometric discussion; leaves and irregular sheets still forced into a rectangle; a later roll model.
- **Blocks.** Any scientific claim about rolls or non-rectangular supports. P4 claims beyond a rectangular synthetic leaf wait on this question.

### Q-SCI-02

- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-02)
- **Question.** How are the shared page frame's width and height ranges chosen?
- **Why it matters.** The project has one `PageFrame`. Width and height are ranges, not a point size, and not a size owned by one assembly. Treating an estimated size as the historical page overstates the evidence.
- **Options.** Ranges taken from a catalogue record; ranges set by an explicit prior; ranges left wide until a later measurement.
- **Blocks.** A P4 scientific claim beyond the synthetic fixture. On that fixture the generator's page size is a `BenchmarkLabel`, and it is ground truth for the fixture only.

### Q-SCI-03

- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-03)
- **Question.** Rigid placement only, or must the first algorithm model shrinkage, cockling, and gaps between edges?
- **Why it matters.** Real parchment often fails to meet in a rigid plane.
- **Options.** Rigid placements and edges that must meet; rigid placements that allow a recorded gap; a non-rigid warp.
- **Blocks.** A P4 scientific claim on real parchment. The synthetic fixture can follow the rigid proposal. Anisotropic shrinkage is [Q-SCI-20](ALGORITHM.md#q-sci-20).

### Q-SCI-04

- **Status.** Closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md) and [P5-01](../tasks/P5-01.md).
- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-04)
- **Decision.** One model covers all polytonic Greek. Separate majuscule and minuscule models are not used. Nomina sacra, abbreviations, and mixed-script pages are recorded under their own `script` or `language` tag and left unscored. Storage is unchanged. A reading carries `script` and `language`. Stored text is Unicode NFC. Comparison and matching may strip accents and normalize final sigma. Storage never does those stripping steps. PP-OCRv6 medium emits Unicode NFD. An implementation normalizes that output to NFC before storage. That step is an adapter. It is not a change to the storage rule, and this close-out does not implement it. [P5-02](../tasks/P5-02.md) normalizes model output to NFC before storage. The PP-OCR card does not say "polytonic" and does not claim majuscule, papyrus, or inscription coverage. The product scope remains one model for all polytonic Greek, and this is the chosen model.
- **Blocks.** Nothing further for the hand scope or for storing those pages. Scoring that expands abbreviations or flattens nomina sacra stays out. [Q-SCI-16](EVALUATION.md#q-sci-16) is closed by [P5-03](../tasks/P5-03.md). The abbreviation policy is frozen. [P5-04](../tasks/P5-04.md) reports character error rate on a frozen synthetic line fixture. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. The card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations only and are not compared with this figure. P5's official exit criteria are met. [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block that exit. [Q-SCI-15](EVALUATION.md#q-sci-15) still blocks an accuracy claim on a real manuscript.

### Q-SCI-05

- **Status.** Closed by [P6-01](../tasks/P6-01.md). No ADR: the question does not touch evidence semantics, project format, a public API, or privacy policy. Supplied text already has epistemic class `hypothesis` on a scholarly restoration. This scoring treatment does not re-type a grapheme. Andu approved the policy on 2026-11-15 (Asia/Hong_Kong), in the Elon · Coding chat, after [P5-04](../tasks/P5-04.md) (PR #28) merged to master.
- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-05)
- **Decision.** Yes, include supplied text with an explicit label and a recorded treatment. Language scoring may use supplied letters only with that label and treatment. Language still does not create a join that geometry rejected. Training on scholarly restoration stays out of scope. [P6-02](../tasks/P6-02.md) implements `admitted_reading_language` version `1`. Supplied letters enter a score only with the label and treatment recorded in that run's parameter blob. The stage still does not train on scholarly restoration and does not create a join.
- **Blocks.** Nothing further for this policy. Calibration-uncertainty propagation is implemented by [P6-04](../tasks/P6-04.md). The declared weighted sum is implemented by [P6-05](../tasks/P6-05.md).

### Q-SCI-06

- **Owning document.** [DATA_MODEL.md](DATA_MODEL.md#q-sci-06)
- **Question.** How are bleed-through and show-through represented?
- **Why it matters.** Ink from the opposite face can be segmented as text. The representation decides whether that ink is a reading on this face, a link to the other face, or a flagged region with no reading.
- **Options.** Ignore show-through in the first reading model and treat it as a known failure; store a region flagged as possible show-through without a reading; register the two faces and attribute the ink to one of them.
- **Blocks.** The P5 reading model for opposite-face ink. The first algorithm contract names bleed-through as a failure mode and does not represent it as a reading.

### Q-SCI-07

- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-07)
- **Question.** Are joins pairwise only, or may three fragments meet in one hypothesis?
- **Why it matters.** Tear corners often involve more than two pieces. The hypothesis shape has to say so, or the pairwise poses have to imply the meeting.
- **Options.** Pairwise joins only, with a triple point emerging from consistent pairs; an explicit three-fragment hypothesis type.
- **Blocks.** Adding a triple-fragment type before P3. P3 may implement pairwise joins under this labeled proposal.

### Q-SCI-08

- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-08)
- **Question.** What makes two assemblies distinct inside top-N?
- **Why it matters.** Without a diversity rule, the top of the list can be the same placement with tiny pose changes. A diversity rule chosen after seeing results is evaluation leakage.
- **Options.** A minimum pose distance in page millimetres; a minimum difference in the set of joins; no diversity filter, so top-N is the N highest assembly scores on the `physical` channel.
- **Blocks.** A diversity claim in P4. Until the question closes, the search applies no near-duplicate filter.

### Q-SCI-09

- **Status.** Closed by [ADR-0009](adr/0009-separate-score-channels.md), accepted as option 2, and by [P6-01](../tasks/P6-01.md). Andu accepted the ADR on 2026-11-15 (Asia/Hong_Kong), in the Elon · Coding chat, after [P5-04](../tasks/P5-04.md) (PR #28) merged to master.
- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-09)
- **Decision.** Store `physical`, `htr`, and `language` as separate channels, and also allow a declared weighted sum in the parameter blob as the default sort. This close-out does not pick weight values and does not write a fused value. Accepting option 2 is an algorithm change. The later implementation needs a benchmark comparison on the frozen fixture. This close-out does not write that comparison. Language scoring may annotate only hypotheses the physical search already admitted. It does not create joins. Scores remain uncalibrated ranking features. They are not probabilities.
- **Blocks.** Nothing further for the fusion policy. [P6-05](../tasks/P6-05.md) implements `declared_weighted_sum` version `1`. Rank joins stays on the `physical` channel.

### Q-SCI-10

- **Owning document.** [SCAN_PROTOCOL.md](SCAN_PROTOCOL.md#q-sci-10)
- **Question.** Which calibration target and scale-error bound are required?
- **Why it matters.** Join ranking in millimetres is only as good as the scale observation. A number stated too early becomes a false standard.
- **Options.** A ruler; a dot grid or checker target; an institution-specific target. Separately, the scale-error bound may be unset until a study, or set to a percent before P1 calibration tests. A file-header resolution is not an option. It never populates calibration.
- **Blocks.** Treating any numeric imaging threshold as validated. Blocks P1 calibration acceptance tests that would enforce a specific target or error bound. The accepted media types are decided ([ADR-0014](adr/0014-stdlib-lossless-tiff.md) for TIFF, [ADR-0026](adr/0026-png-jpeg-ingest.md) for PNG and JPEG) and are not part of this question. A scale target in frame and at least 600 ppi at object scale remain a provisional bar, not a decision.

### Q-SCI-11

- **Status.** Closed by [ADR-0011](adr/0011-frame-conventions.md).
- **Owning document.** [ADR-0011](adr/0011-frame-conventions.md)
- **Decision.** `fragment_local_mm` origin is the centroid of the outline revision cited by `CoordinateFrame.establishing_outline_revision_id`. That citation is the mask, it is fixed when the frame is created, and a later revision does not move it. Axes are `+x` right, `+y` down, millimetres. `page_global_mm` origin is the corner with the smallest x and the smallest y, at coordinate (0, 0), with the same axes. Width and height ranges are measured from that origin. `source_pixels` uses those axes with its origin at the top-left pixel. Stored frames repeat that convention as redundancy.
- **Blocks.** Nothing. The synthetic generator writes coordinates in this convention.

### Q-SCI-12

- **Status.** Closed by [ADR-0011](adr/0011-frame-conventions.md).
- **Owning document.** [ADR-0011](adr/0011-frame-conventions.md)
- **Decision.** Same decision as Q-SCI-11. The fragment-local origin is the centroid of the cited outline revision and does not move when that revision is superseded. The page origin is the corner with the smallest x and the smallest y, at coordinate (0, 0).
- **Blocks.** Nothing.

### Q-SCI-13

- **Owning document.** [DATA_MODEL.md](DATA_MODEL.md#q-sci-13)
- **Question.** What does a `GapRegion` denote: absent support, absent ink, or an editorial lacuna?
- **Why it matters.** `missing` is not a grapheme status. A gap is a `GapRegion` on a page hypothesis. The three situations remain different, and the stored schema does not store a separate label for each.
- **Options.** Leave the `GapRegion` unlabeled as to which of the three it denotes; store that distinction on the `GapRegion`.
- **Blocks.** Storing the distinction. [ADR-0023](adr/0023-unlabeled-gap-markers.md) lifts the P8 block on emitting lacunae as a distinct label for unlabeled markers only. Emitting lacunae as a distinct label still needs this question closed. P5 and P8 do not emit a grapheme status `missing`.

### Q-SCI-14

- **Status.** Closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md) and [P5-01](../tasks/P5-01.md).
- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-14)
- **Decision.** The model is PP-OCRv6 medium, file `medium.safetensors`, by Benjamin Kiessling, ALMAnaCH, Inria Paris, published 4 August 2026, v1. The canonical record is <https://zenodo.org/records/21788410> and <https://doi.org/10.5281/zenodo.21788410> (`10.5281/zenodo.21788410`). An unofficial Hub mirror is not canonical. The license is Apache License 2.0 (<https://www.apache.org/licenses/LICENSE-2.0>). Attribution and notices are required. Some training datasets are private and not redistributable. That does not change the Apache-2.0 grant on the published weights. Zenodo does not publish a SHA-256 for `medium.safetensors`. This record does not supply one. The Zenodo MD5 is `e3411a453ce3b9e9efae3f8631d85762`. That MD5 is not a provenance `model_hash`. The record states 63.8 MB. Official use on the card is Kraken >= 7.1.0, `ocr -m medium.safetensors`. Ancient Greek training sources listed on the card are EPARCHOS, HPGTR, HTR_CPgr23 (Palatinus graecus 23), and Stavronikita Monastery collections 53, 79, and 114, plus private datasets and synthetic augmentation. The card cites Ancient Greek CER 7.21% and WER 44.03% on 451 lines, greedy CTC, NFD and whitespace. Those figures are the card's. Weights are supplied from a local path in the default process. A network download is allowed only after a later, separate implementation approval. [ADR-0001](adr/0001-local-only-processing.md) stays in force. This close-out does not fetch the file and does not add it to Git. The model was chosen because it is the licensed multi-corpus Ancient Greek handwriting model. Licensed alternatives that were found are also Kraken models. The only native `.pt` candidate found had no license on its model card. Approved by [ADR-0019](adr/0019-htr-weight-fetch.md): one user-initiated HTTPS GET of `medium.safetensors` from zenodo.org. The SHA-256 pin is in `prw.model_cache`, confirmed against Zenodo MD5 `e3411a453ce3b9e9efae3f8631d85762`.
- **Blocks.** Nothing further for the named model, its license, or the local-path rule. A download remains a separate implementation approval. Approved by [ADR-0019](adr/0019-htr-weight-fetch.md). The fetch command is `prw model fetch`. The SHA-256 pin is in `prw.model_cache`. [Q-SCI-16](EVALUATION.md#q-sci-16) is closed by [P5-03](../tasks/P5-03.md). The abbreviation policy is frozen. [P5-04](../tasks/P5-04.md) reports character error rate on a frozen synthetic line fixture. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. The card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations only and are not compared with this figure. P5's official exit criteria are met. [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block that exit. [Q-SCI-15](EVALUATION.md#q-sci-15) still blocks an accuracy claim on a real manuscript.

### Q-SCI-15

- **Status.** Partially closed on 9 December 2026 (Asia/Hong_Kong). Andu decided the permitted-corpus rule. No ADR: that rule does not touch evidence semantics, project format, a public API, or privacy policy. The question stays open for any accuracy claim on real manuscripts.
- **Owning document.** [EVALUATION.md](EVALUATION.md#q-sci-15)
- **Question.** Which evaluation corpora are permitted, and under what license?
- **Decision.** Published images stored outside Git under a named license and cited by hash. This matches and generalizes the 8 November 2026 partial answer for The Metropolitan Museum of Art Open Access (CC0), Cleveland Museum of Art Open Access (CC0 when the image itself is CC0), and Wikimedia Commons files whose file page states a public-domain tag, CC0, or CC BY. The license review for those three sources remains [pilot-public-corpus.md](pilot-public-corpus.md). The operator steps for a local file, a checksum, and a scale note are [pilot-import-path.md](pilot-import-path.md). One worked file is [pilot-first-run.md](pilot-first-run.md). A corpus is permitted only when a named license is recorded and the image is cited by hash. This decision does not record a license for any other corpus. It does not lift the block on accuracy claims on real manuscripts. That block stays explicit.
- **Blocks.** Any accuracy claim on real manuscripts. In-repo benchmark material stays synthetic. Nothing further for the permitted-corpus rule.

### Q-SCI-16

- **Status.** Closed by [P5-03](../tasks/P5-03.md). No ADR: the question does not touch evidence semantics, project format, a public API, or privacy policy. Andu approved the policy on 2026-11-14 (Asia/Hong_Kong), after [P5-02](../tasks/P5-02.md) merged to master.
- **Owning document.** [EVALUATION.md](EVALUATION.md#q-sci-16)
- **Decision.** Lines the operator tags as a nomen sacrum, an abbreviation, or mixed-script stay unscored and are excluded from the character-error set. Every other scored line is compared as written. Abbreviations are not expanded. [ADR-0010](adr/0010-local-greek-htr-runtime.md) already records that abbreviation expansion can be unpredictable. Storage stays Unicode NFC. This close-out does not change the storage rule. Comparison may still strip accents and normalize final sigma, as the data model already allows. Storage never does those stripping steps. The policy is frozen before any reportable run. The PP-OCRv6 medium model card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations only. This close-out reports no workbench character-error number. [P5-04](../tasks/P5-04.md) later reports the synthetic-fixture rate. The scored total is edit distance 1 over reference length 22. That number does not measure Ancient Greek handwriting, scholarly acceptability, or the model card, and it is not compared with the card's cited 7.21% CER or 44.03% WER.
- **Blocks.** Nothing further for the abbreviation policy. [P5-04](../tasks/P5-04.md) reports character error rate on a frozen synthetic line fixture. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. P5's official exit criteria are met. The report is what makes the synthetic-fixture number reportable under the frozen policy. [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block that exit. [Q-SCI-15](EVALUATION.md#q-sci-15) still blocks an accuracy claim on a real manuscript.

### Q-SCI-17

- **Owning document.** [EVALUATION.md](EVALUATION.md#q-sci-17)
- **Question.** Is a human outline the ground truth for fragment detection, and what is the annotator protocol?
- **Why it matters.** A single corrected outline can be one expert's trace. Calling it ground truth needs a protocol.
- **Options.** One expert outline is the reference; two annotators and a stated agreement rule; synthetic generator polygons are the only reference until a protocol exists.
- **Blocks.** A P2 accuracy claim against human outlines. Synthetic outline agreement against generator polygons can proceed without this question. A corrected outline is `interpretation` under [ADR-0013](adr/0013-human-outline-correction.md), which closed [Q-PRD-08](PRD.md#q-prd-08). This question still blocks an accuracy claim against human outlines.

### Q-SCI-18

- **Owning document.** [SCAN_PROTOCOL.md](SCAN_PROTOCOL.md#q-sci-18)
- **Question.** Are multispectral or other modalities in scope later?
- **Why it matters.** Extra bands change the source-image model, the checksum story, and what a capture of a fragment is.
- **Options.** Visible-light captures only, including later phases; a later phase for registered multispectral or other bands; a single source file that already stacks bands.
- **Blocks.** Any ingest path for non-visible modalities. The first product lists multispectral capture as a non-goal in the [PRD](PRD.md#non-goals).

### Q-SCI-19

- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-19)
- **Question.** Is hair side versus flesh side a join constraint?
- **Why it matters.** Skin side is sometimes visible and can rule out a contact. It is also easy to misread.
- **Options.** Unused; recorded and shown, not scored; a hard constraint; a feature inside the `physical` channel.
- **Blocks.** Using hair or flesh side in P3. Whether the first product records it at all is [Q-PRD-10](PRD.md#q-prd-10).

### Q-SCI-20

- **Owning document.** [ALGORITHM.md](ALGORITHM.md#q-sci-20)
- **Question.** Is anisotropic shrinkage residual error or a modeled transform?
- **Why it matters.** A single uniform scale cannot represent different shrinkage along the two skin directions. Fitting a richer transform can absorb the wrong join.
- **Options.** Report shrinkage as residual error and do not fit it; keep the single uniform scale that already lives on `CalibrationTransform` and do not add a second axis; fit a two-axis scale; fit a richer warp.
- **Blocks.** A shrinkage model. The ADR-0008 proposal leaves shrinkage as residual error until this question closes. See also [Q-SCI-03](ALGORITHM.md#q-sci-03).

## Privacy

### Q-PRI-01

- **Status.** Closed by [ADR-0018](adr/0018-sync-root-warning.md). Andu decided on 9 December 2026 (Asia/Hong_Kong).
- **Owning document.** [SECURITY_AND_PRIVACY.md](SECURITY_AND_PRIVACY.md#q-pri-01)
- **Question.** Should the app warn when the project directory is inside a cloud-sync folder?
- **Decision.** Warn when the path is under a known sync root. Project creation is not refused. `prw sync-check` reports a known root. `prw project init` and opening a project run the same check. An export directory or a model-cache path is checked when that path is passed.
- **Blocks.** Nothing further for the warning policy. The warning is shown on project creation and on open. It is also shown for an export directory or a model-cache path when that path is passed.

### Q-PRI-02

- **Status.** Closed by [ADR-0021](adr/0021-export-omits-actor-strings.md). Andu accepted D12 on 2026-12-16 and confirmed the ADR text on 2026-12-20.
- **Owning document.** [SECURITY_AND_PRIVACY.md](SECURITY_AND_PRIVACY.md#q-pri-02)
- **Question.** Must exports be able to omit operator names?
- **Decision.** Exports omit actor strings by default. An opt-in switch includes them. The omitted fields are `ValidationDecision.actor`, `StatusEvent.actor`, `ScholarlyRestoration.actor`, `operator_id`, `session_id`, and `ProtocolException.recorded_by`. Omission drops those fields from the exported records. Stored project rows stay unchanged. Actor strings stay stored. This close-out does not add an operator name field. The switch name is `--include-actor-strings`.
- **Blocks.** Nothing further for the export rule on actor strings. `prw export` omits those fields unless `--include-actor-strings` is set.

### Q-PRI-03

- **Status.** Closed by [ADR-0022](adr/0022-free-text-restriction-note.md). Andu accepted D12 on 2026-12-16 and confirmed the ADR text on 2026-12-20.
- **Owning document.** [SECURITY_AND_PRIVACY.md](SECURITY_AND_PRIVACY.md#q-pri-03)
- **Question.** Do museum or archive agreements need an access-restriction field on a project?
- **Decision.** A project may store a free-text restriction note. Every export displays that note. When no note is stored, every export states that no restriction note is stored. The note does not block export. There is no structured flag that refuses export until the operator confirms. The current note is the latest `restriction_note` row. `prw export` displays that note and does not refuse because of it.
- **Blocks.** Nothing further for the access-restriction policy. The note is stored on the project. `prw export` displays it.

## Engineering

### Q-ENG-01

- **Status.** Closed by [ADR-0007](adr/0007-project-persistence.md). Andu decided on 2026-12-16.
- **Owning document.** [ARCHITECTURE.md](ARCHITECTURE.md#q-eng-01)
- **Question.** Content-addressed files, SQLite, or both?
- **Why it matters.** The store is the project format. Changing it later requires a migration and stop-and-ask.
- **Options.** A directory of content-addressed files plus JSON records; a single SQLite database with originals stored as files beside it; SQLite for records and content-addressed files for originals, which is the layout sketched in the architecture.
- **Decision.** Option 3. SQLite records use the standard-library `sqlite3` module. Original images are content-addressed files. Append-only storage is enforced by triggers that reject UPDATE and DELETE on hypothesis tables. This close-out does not write the schema, the triggers, or a migration. No new runtime dependency is added.
- **Blocks.** Nothing further for the project-format choice. Schema version 1 is `prw.store`. Pilot-05 keeps the review session in memory unless a caller opens a project. Changing the layout later still requires a migration and stop-and-ask.

### Q-ENG-02

- **Status.** Closed by [P1-01](../tasks/P1-01.md). No ADR: the question does not touch evidence semantics, project format, a public API, or privacy policy.
- **Owning document.** [ARCHITECTURE.md](ARCHITECTURE.md#q-eng-02)
- **Decision.** Minimum Python is 3.12. The layout is `src/`. The distribution name is `parchment-workbench`. The import package is `prw`.
- **Blocks.** Nothing further for packaging.

### Q-ENG-03

- **Status.** Closed by [ADR-0010](adr/0010-local-greek-htr-runtime.md) and [P5-01](../tasks/P5-01.md).
- **Owning document.** [ARCHITECTURE.md](ARCHITECTURE.md#q-eng-03)
- **Decision.** The product-facing HTR runtime is Kraken >= 7.1.0. This supersedes an earlier lean toward PyTorch with local weights. Kraken uses PyTorch underneath. A first-party `torch.load` trainer is not the runtime. Weights are the local file `medium.safetensors` (PP-OCRv6 medium). The default process does not download them. [P5-02](../tasks/P5-02.md) adds Kraken >= 7.1.0 in the optional `htr` group and the unfrozen `recognize` command. The group is not a default group. The Kraken package license is Apache-2.0, recorded on that ticket. A weight download remains a separate approval. The weight license is Apache-2.0, recorded in the ADR. The model was chosen because it is the licensed multi-corpus Ancient Greek handwriting model. Licensed alternatives that were found are also Kraken models. The only native `.pt` candidate found had no license on its model card. Approved by [ADR-0019](adr/0019-htr-weight-fetch.md): one user-initiated HTTPS GET of `medium.safetensors` from zenodo.org. The SHA-256 pin is in `prw.model_cache`, confirmed against Zenodo MD5 `e3411a453ce3b9e9efae3f8631d85762`.
- **Blocks.** Nothing further for the runtime choice. [Q-SCI-16](EVALUATION.md#q-sci-16) is closed by [P5-03](../tasks/P5-03.md). The abbreviation policy is frozen. [P5-04](../tasks/P5-04.md) reports character error rate on a frozen synthetic line fixture. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. P5's official exit criteria are met. [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block that exit.

### Q-ENG-04

- **Owning document.** [ARCHITECTURE.md](ARCHITECTURE.md#q-eng-04)
- **Question.** Geometry library versus an in-house implementation, including license?
- **Why it matters.** Join and assembly geometry need robust polygons. A library adds a license obligation.
- **Options.** An in-house implementation of the rigid operations the algorithm contract needs; a documented geometry library chosen with its license at implementation time.
- **Blocks.** P3 and P4 implementation choices. The algorithm contract does not name a library.

### Q-ENG-05

- **Status.** Closed by [ADR-0014](adr/0014-stdlib-lossless-tiff.md) and [PILOT-03](../tasks/PILOT-03.md).
- **Owning document.** [ADR-0014](adr/0014-stdlib-lossless-tiff.md)
- **Decision.** No new runtime dependency. `struct` and `zlib` from the Python standard library read classic lossless TIFF. The synthetic fixture layout keeps decoder `synthetic_uncompressed_tiff` version `1`. Every other accepted master records `lossless_tiff` version `1`. Epistemic class is unchanged. Header resolution is not `pixels_per_mm`.
- **Blocks.** Nothing further for the TIFF library. Refused layouts are in the ADR. The project format is [ADR-0007](adr/0007-project-persistence.md), which closes [Q-ENG-01](ARCHITECTURE.md#q-eng-01). Schema version 1 is `prw.store`.

### Q-ENG-06

- **Status.** Closed on 9 December 2026 (Asia/Hong_Kong). Andu decided. No ADR: the decision does not touch evidence semantics, project format, a public API, or privacy policy. [ADR-0005](adr/0005-qt-shell-and-headless-core.md) already requires work off the UI thread and does not choose the isolation mechanism. This decision chooses a process for P7. See [ADR-0015](adr/0015-thin-review-window.md).
- **Owning document.** [ARCHITECTURE.md](ARCHITECTURE.md#q-eng-06)
- **Question.** Worker thread or worker process for expensive jobs?
- **Decision.** A worker process that calls the same use-case entry points as the CLI. The current review window still runs rank on a Qt thread. This close-out does not change that runtime and does not add a worker process.
- **Blocks.** Nothing further for the isolation mechanism. The process is `python -m prw.worker`. The default workbench executor stays `thread`. P1 CLI work can still run in the foreground process.
