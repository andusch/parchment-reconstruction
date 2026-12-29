# Evaluation

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)
- Open-question index: [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md)

This document states how an algorithm change is claimed as an improvement. A benchmark is a local write under `benchmarks/`. It is not a network publication. Join recall, placement error, character error, line region agreement, and language-score quality write those local reports. [Q-SCI-15](#q-sci-15) still blocks an accuracy claim on a real manuscript.

## Principles

- Ground truth is a `BenchmarkLabel` record. It is frozen before scoring.
- Ground truth is not edited to make a check pass.
- The `BenchmarkLabel` store is a separate SQLite or JSON store under `benchmarks/`. It is never written into the project evidence database. It is the only place a ground-truth label is allowed. Solver code paths never read it. Agent rule 13 names this store.
- Real manuscript images stay outside Git. In-repo evaluation material is synthetic. Published images may be stored outside Git under a named license and cited by hash ([Q-SCI-15](#q-sci-15)). A corpus is permitted only when that license is recorded and the image is cited by hash. The 8 November 2026 license review for The Metropolitan Museum of Art Open Access (CC0), Cleveland Museum of Art Open Access (CC0 when the image itself is CC0), and Wikimedia Commons files tagged public domain, CC0, or CC BY is [pilot-public-corpus.md](pilot-public-corpus.md). The operator steps for one file from that set are [pilot-import-path.md](pilot-import-path.md). One worked file is [pilot-first-run.md](pilot-first-run.md). Those notes do not lift the block on accuracy claims. [Q-SCI-15](#q-sci-15) still blocks any accuracy claim on a real manuscript.
- Synthetic tears measure geometry under the generator's cuts. They do not measure ink loss, script, or parchment warp.
- A scholar's acceptance of rank 1 is a decision record. It is not accuracy.
- Every algorithm change publishes a comparison against the previous benchmark record on the same frozen fixture.
- K, fusion weights, and the abbreviation policy are selected before the evaluation set is scored. They are not selected after seeing that set. The abbreviation policy is the closed decision in [Q-SCI-16](#q-sci-16). Storage stays NFC.

## BenchmarkLabel

`BenchmarkLabel` is the legal home of benchmark ground truth.

- The store is SQLite or JSON under `benchmarks/`.
- It is never a table in the project evidence database. Solver code paths never read it.
- A label may name a fixture join, placement, or reading that the generator or a frozen protocol calls true for that fixture.
- Project entities still forbid `truth`, `correct_join`, and `original_text`.
- An algorithm change writes a comparison against the previous local record in this store. That write is what "publish a benchmark" means.

## Synthetic-tear fixture contract

The generator writes fixtures outside the checkout. This repository does not commit those images.

Fragment-local coordinates follow [ADR-0011](adr/0011-frame-conventions.md). `fragment_local_mm` has its origin at the centroid of the establishing outline polygon, `+x` right, `+y` down, in millimetres. `page_global_mm` uses the same axes. Placements and ground-truth transforms use that convention.

A fixture includes:

- A generated page image and the generator's fragment polygons.
- The generator's cut curves, join set, and placements in `page_global_mm`.
- The generator's scale, so millimetres per pixel are known.
- A parameter blob and `random_seed`. The generator uses randomness, so `random_seed` is required. The blob is canonical JSON: sorted keys, UTF-8, no insignificant whitespace. Its hash is `sha256:` followed by the lowercase hexadecimal digest. The blob names these configurable parameters: missing-fragment percentage, edge erosion, rotation, and lighting variation.
- A manifest of SHA-256 digests for every generated image.

A missing fragment is an omitted piece of the generated page. It is not grapheme status `missing`.

Ground truth for the joins, the placements, and the generator page is written only to the [BenchmarkLabel](#benchmarklabel) store under `benchmarks/`. The contract forbids writing that ground truth into any project database. Solver code paths never read that store. A known join is a `BenchmarkLabel`. It is not a `correct_join` field on a project entity. The rows are frozen when the fixture is accepted into the benchmark set. A later algorithm may read the images and the manifest. It does not read the `BenchmarkLabel` joins during inference. Synthetic outline agreement uses the generator's polygons and does not require a human annotator.

The fixture does not authorize a claim about a real manuscript.

## Metrics

Each metric has a unit and a limit on what it means. No target threshold is set.

### Checksum and protocol conformance

- **Unit.** Pass or fail per source image against the [acceptance checklist](SCAN_PROTOCOL.md#acceptance-checklist).
- **Does not measure.** Reconstruction quality, scale accuracy, or the historical correctness of a join.

### Outline agreement

- **Unit.** Intersection-over-union between a predicted polygon and a reference polygon, in a named frame.
- **Reference.** The generator polygon on a synthetic fixture. A human outline is a reference only after [Q-SCI-17](#q-sci-17).
- **Does not measure.** Whether two fragments join, or whether the reading is right.

### Line region agreement

- **Unit.** Intersection-over-union between a predicted line region and a generator region, both polygons in `fragment_local_mm`. Mixed frames are refused.
- **Reference.** A frozen `kind: line_geometry` row from the synthetic page-of-lines fixture. The row stores a baseline and a region. It stores no transcription and no order index. `detect-lines` writes `line_detection/line-detection-0001.json`. Every reference region is listed. An unmatched reference is included at intersection-over-union 0. A predicted region with no reference is listed and kept. There is no pass threshold and no single best score.
- **Does not measure.** Baseline distance, reading order, or accuracy on a real manuscript. [Q-SCI-15](#q-sci-15) stays open. The claim on that report is a synthetic-fixture result.

### Scale error

- **Unit.** Percent error of recovered millimetres per pixel against the fixture's known scale.
- **Does not measure.** Local shrinkage, cockling, or the correct page size.

### Join recall at K

- **Unit.** The fraction of known synthetic joins that appear in the top K of the `physical` channel.
- **Predeclaration.** K is fixed in the benchmark record before the evaluation fixtures are scored.
- **Does not measure.** That the top-ranked join is the historical join on real parchment. The metric applies to synthetic tears.

### False-join rate at K

- **Unit.** The fraction of the physical-channel top K join hypotheses that are not a frozen synthetic join in the BenchmarkLabel store.
- **Predeclaration.** K is fixed in the benchmark record before the evaluation fixtures are scored. The K values are the same values recorded for join recall at K.
- **Denominator.** When fewer than K candidates exist, the candidates that exist form the denominator and that count is recorded. When no candidate exists the rate is undefined and the report records that fact instead of a number.
- **Ties.** A tie at the cutoff is resolved only by the existing tie-break: physical score descending, then content-derived join id ascending bytewise. The report records this rule. No additional tie inclusion is applied.
- **Not the recall complement.** Recall counts known joins that were found. False-join rate counts proposed joins that are not known joins. The two metrics have different denominators and are not 1 minus each other.
- **Does not measure.** Historical correctness on real parchment. The metric applies to synthetic tears. [Q-SCI-15](#q-sci-15) stays open.

### Assembly coverage

- **Unit.** For each assembly in the predeclared top N, the fraction of fixture fragments that the assembly places, plus the count of unplaced fragments and any recorded gap hypotheses.
- **Predeclaration.** N is fixed in the benchmark record before scoring. N is the same value recorded for end-to-end join presence.
- **Distribution.** The report lists every assembly in the top N, not only rank 1.
- **Unplaced and gaps stay recorded.** An unplaced fragment or a gap hypothesis is counted and listed. The metric does not force a complete page and does not infer a missing fragment.
- **Does not measure.** Real-manuscript coverage. Placement error stays a separate metric. [Q-SCI-15](#q-sci-15) stays open.

### Placement error

- **Unit.** Root-mean-square error, in page millimetres, between placed fragment landmarks and the generator's landmarks, on synthetic tears.
- **Does not measure.** Error on warped or shrunken real parchment. See [Q-SCI-03](ALGORITHM.md#q-sci-03) and [Q-SCI-20](ALGORITHM.md#q-sci-20).

### Relative placement error

- **Unit.** Root-mean-square error, in page millimetres, between placed fragment landmarks after one aligning rigid transform and the generator's landmarks, on synthetic tears.
- **Definition.** The anchor fragment is the placed fragment with the least fragment id bytes (the same anchor rule as the assembly search). One rigid transform (rotation and translation only, no scale, no reflection) maps the assembly's placed pose of the anchor fragment onto that fragment's frozen `kind: placement` label. That same transform is applied to every other placed fragment's pose, and the RMSE between the aligned predicted landmarks and the label landmarks is reported for each other placed fragment. An assembly with one placed fragment has no value.
- **Does not measure.** The global page offset and rotation. The existing placement-error metric keeps those and stays unchanged. This metric isolates internal relative placement consistency. It does not measure error on warped or shrunken real parchment. See [Q-SCI-03](ALGORITHM.md#q-sci-03) and [Q-SCI-20](ALGORITHM.md#q-sci-20).

### Character error rate

- **Unit.** Character error rate after the Unicode policy in [Q-SCI-16](#q-sci-16), frozen before any reportable run.
- **Predeclaration.** [Q-SCI-16](#q-sci-16) is closed by [P5-03](../tasks/P5-03.md). Lines the operator tags as a nomen sacrum, an abbreviation, or mixed-script stay unscored and are excluded from the character-error set. The tag tokens are `nomen-sacrum`, `abbreviation`, and `mixed-script`, on the line's `script` or `language`. Every other scored line is compared as written. Abbreviations are not expanded. Storage stays Unicode NFC. Comparison may still strip accents and normalize final sigma. Storage never does those stripping steps. [P5-04](../tasks/P5-04.md) reports the rate with the unfrozen `character-error` command. The first number is on a frozen synthetic line fixture. The reader `synthetic_line_slots` version `1` decodes code-point slots. It is not handwriting recognition and it uses no model. Five lines are scored and three are excluded. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. The PP-OCRv6 medium model card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations only and are not compared with this figure.
- **Does not measure.** Ancient Greek handwriting, scholarly acceptability, translation quality, language-channel quality, or the PP-OCRv6 medium model card.

### Language-score quality

- **Unit.** The fraction of evaluation items on which the `language` channel ranks a known reading above a stated alternative. The known reading and the alternative are frozen with the fixture.
- **Reference.** A frozen `kind: language_reading_pair` row from fixture `synthetic_language_quality` version `1`. The known reading is `λογος`. The stated alternative is `λογο`. One evaluation item is two join hypotheses of the same type, both already admitted by a physical `ScreeningEvent`. `admitted_reading_language` version `1` scores both joins. The item counts as a success when the known-reading join has the strictly higher `language` score. A tie counts as a miss. `language-quality` writes `language_quality/language-quality-0001.json`. The claim on that report is a synthetic-fixture result.
- **Does not measure.** Character error rate. Perplexity is not this metric and is not reported as accuracy. [P6-02](../tasks/P6-02.md) writes `eligible_nfc_code_point_count`. That count is not this fraction. [Q-SCI-15](#q-sci-15) still blocks an accuracy claim on a real manuscript.

### End-to-end join presence

- **Unit.** The fraction of synthetic fixtures for which a known join appears inside a predeclared top-N of assemblies.
- **Predeclaration.** N is fixed before scoring.
- **Does not measure.** Real manuscripts, reading quality, or that the rank-1 assembly is historically correct.

## Human review protocol

Human review records what a scholar decided. It does not replace the frozen fixture metrics.

- Show each hypothesis with its rank, its score channels, its epistemic class, and, for a reading, its text status.
- Record `accept`, `reject`, or `defer` as a `ValidationDecision`.
- Keep competing hypotheses.
- Report acceptance of rank 1 as a rate of decisions, beside the frozen metrics, and label it as a decision rate.

Inter-annotator agreement on outlines waits on [Q-SCI-17](#q-sci-17).

## Split discipline

Once fixtures exist, a development set and an evaluation set stay separate. Parameters, K, N, normalization, and any fusion policy are written into the benchmark record before evaluation-set scoring. A result computed after changing those choices on the evaluation set is exploratory. It is not the confirmatory comparison required for an algorithm change.

The fusion policy is accepted: a declared weighted sum in the parameter blob ([Q-SCI-09](ALGORITHM.md#q-sci-09), closed by [P6-01](../tasks/P6-01.md) and [ADR-0009](adr/0009-separate-score-channels.md) option 2). [P6-05](../tasks/P6-05.md) writes `declared_weighted_sum` version `1` with `weight_physical` `1.0` and `weight_language` `0.25`. Those weights stay fixed before scoring. A benchmark does not introduce a private fusion to improve a headline number. The comparison uses the ragged synthetic tear for the physical previous record and fixture `synthetic_language_quality` version `1` for the language inputs. Rank joins stays on the `physical` channel.

## Reporting

A comparison report includes:

- The algorithm name, version, parameter hash, code version, model hash, and seed or its absence.
- The fixture manifest hashes and the ground-truth freeze identifier.
- The full distribution of each metric, not only the best score.
- The previous benchmark record on the same fixture, when one exists.
- The open questions that limit the claim, including any metric that is blocked above.

An algorithm change is incomplete without this comparison. See the benchmark rule in [AGENTS.md](../AGENTS.md).

## Open questions

### Q-SCI-15

Which evaluation corpora are permitted, and under what license?

Partially closed on 9 December 2026 (Asia/Hong_Kong). Andu decided the permitted-corpus rule. No ADR: that rule does not touch evidence semantics, project format, a public API, or privacy policy. The question stays open for any accuracy claim on real manuscripts. Published images are stored outside Git under a named license and cited by hash. This matches and generalizes the 8 November 2026 partial answer for The Metropolitan Museum of Art Open Access (CC0), Cleveland Museum of Art Open Access (CC0 when the image itself is CC0), and Wikimedia Commons files whose file page states a public-domain tag, CC0, or CC BY. The license review for those three sources remains [pilot-public-corpus.md](pilot-public-corpus.md). The operator steps are [pilot-import-path.md](pilot-import-path.md). One worked file is [pilot-first-run.md](pilot-first-run.md). A corpus is permitted only when a named license is recorded and the image is cited by hash. This decision does not record a license for any other corpus. It does not lift the block on accuracy claims on real manuscripts. That block stays explicit.

- Blocks: any accuracy claim on real manuscripts. In-repo benchmark material stays synthetic. Nothing further for the permitted-corpus rule.

### Q-SCI-16

What abbreviation policy applies to character error rate?

Closed by [P5-03](../tasks/P5-03.md). No ADR: the question does not touch evidence semantics, project format, a public API, or privacy policy. Andu approved the policy on 2026-11-14 (Asia/Hong_Kong), after [P5-02](../tasks/P5-02.md) merged to master. Lines the operator tags as a nomen sacrum, an abbreviation, or mixed-script stay unscored and are excluded from the character-error set. Every other scored line is compared as written. Abbreviations are not expanded. [ADR-0010](adr/0010-local-greek-htr-runtime.md) already records that abbreviation expansion can be unpredictable. Storage stays Unicode NFC. This close-out does not change the storage rule. Comparison may still strip accents and normalize final sigma, as the data model already allows. Storage never does those stripping steps. The policy is frozen before any reportable run. The PP-OCRv6 medium model card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations only. [P5-03](../tasks/P5-03.md) reports no number. [P5-04](../tasks/P5-04.md) reports the synthetic-fixture rate after this freeze. The operator tags are `nomen-sacrum`, `abbreviation`, and `mixed-script`.

- Blocks: nothing further for the abbreviation policy. [P5-04](../tasks/P5-04.md) reports character error rate on a frozen synthetic line fixture. The scored total is edit distance 1 over reference length 22. That number is a synthetic-fixture result. It does not measure Ancient Greek handwriting, scholarly acceptability, or the model card. The card figures are not compared with it. P5's official exit criteria are met. The report is what makes the synthetic-fixture number reportable under the frozen policy. [Q-SCI-06](DATA_MODEL.md#q-sci-06) and [Q-SCI-13](DATA_MODEL.md#q-sci-13) stay open and do not block that exit. [Q-SCI-15](#q-sci-15) still blocks an accuracy claim on a real manuscript.

### Q-SCI-17

Is a human outline the ground truth for fragment detection, and what is the annotator protocol?

A single corrected outline can be one expert's trace. Calling it ground truth needs a protocol.

- Options: one expert outline is the reference; two annotators and a stated agreement rule; synthetic generator polygons are the only reference until a protocol exists.
- Blocks: a P2 accuracy claim against human outlines. Synthetic outline agreement against generator polygons can proceed without this question. A corrected outline is `interpretation` under [ADR-0013](adr/0013-human-outline-correction.md), which closed [Q-PRD-08](PRD.md#q-prd-08). This question still blocks an accuracy claim against human outlines.
