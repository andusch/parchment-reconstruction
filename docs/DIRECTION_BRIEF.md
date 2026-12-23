# Parchment Reconstruction

**Agent Direction Brief: findings, architecture decisions, and execution gates**

Mangalia pilot -> Vesuvius Challenge  |  Audit basis: commit ff48ede on master

> **PURPOSE: Give the next engineering agent a binding direction for completing the project. This is not permission to claim that reconstruction, historical accuracy, or competition readiness has already been achieved.**

> **TRACK PRIORITY (confirmed by Andu, 2026-12-23): Mangalia is the first track. Vesuvius is a go only after finishing Mangalia. Mangalia scans (expected with dimensions) are not yet in hand.**

## 1. North-star goal

Build a local-first, expert-in-the-loop system that accepts incomplete, damaged, and uncertain fragment evidence and returns ranked, auditable physical and textual reconstruction hypotheses. A scholar must be able to inspect alternatives, record decisions, and recompute the evidence chain.

The journey has two related but distinct tracks. Mangalia is the first proof that the system can handle real-world 2D fragment evidence under damage and missing metadata. Vesuvius is a separate CT-volume, surface, flattening, ink-detection, and reading problem. Shared infrastructure does not make the algorithms interchangeable.

> **DIRECTION: Preserve the evidence kernel. Replace the brittle solver path. Earn each stage with measured results. Do not start with more UI, documentation, language scoring, or presentation features.**

## 2. Non-negotiable operating rules

- Original source bytes are immutable and checksum-verified. Never edit a master to make a result pass.
- Keep source pixels, fragment-local millimetres, and page-global millimetres explicit. Never invent scale from a file-header PPI claim.
- Epistemic class is exactly observed, interpretation, or hypothesis. A reading is an interpretation with a producer; acceptance writes a validation decision and does not re-type it.
- Return ranked hypotheses, never algorithmic truth. Missing is not a grapheme status; supplied text belongs only on a scholarly restoration.
- No network or cloud call without explicit implementation approval. Keep real scans and model weights out of Git and out of agent context.
- Every derived artifact records source hashes, the full parameter blob and its SHA-256, algorithm name/version, model hash, code version, and decoder name/version. Record random_seed only when randomness is used.
- Expensive work stays off the Qt UI thread. Core algorithms must run headlessly through the same use cases as the GUI.
- No placeholders, fake results, silent exception handling, or TODO-only implementations. Do not add a runtime dependency without documenting its reason and license.
- Never weaken tests or alter benchmark ground truth to pass CI. Ground truth lives only in the separate BenchmarkLabel store; solver paths never read it.
- Every schema change needs a migration and migration tests. Every algorithm change needs a comparison against the previous local benchmark record.
- Stop and ask before changing public APIs, project format, privacy policy, or scientific evidence semantics. Read AGENTS.md before editing.

## 3. What the current repository actually contains

| Layer | Important paths | Verified reality |
| --- | --- | --- |
| CLI / orchestration | src/prw/cli.py; review.py; assembly_run.py | 27 headless commands; many paths remain in memory unless --project is used. |
| Evidence model | frames.py; outlines.py; joins.py; provenance.py; readings.py | Explicit coordinate frames, epistemic classes, hashes, provenance, and validation records. |
| Algorithms | segment.py; edge_chord.py; pairwise_join.py; assembly_search.py; language.py | 2D threshold segmentation, chord/rectangle heuristics, rigid assembly, and code-point counting. |
| Adapters | ingest.py; lossless_tiff.py; store.py; recognize.py; line_detect.py | Classic TIFF input, SQLite/content-addressed originals, optional Kraken HTR. |
| UI / workers | review_qt.py; workbench_qt.py; ui/; worker/ | Qt review shells; thread executor by default and optional process worker. |
| Evaluation | synthetic_tear.py; join_recall.py; placement_error.py; character_error.py | Primarily synthetic fixtures and synthetic labels, not real-manuscript validation. |

Scale at the audited commit: 84 Python source files (about 40,374 lines), 68 Python test files (about 25,329 lines), 607 collected tests, and about 11,656 lines of docs/tasks. The package is version 0.0.0; APIs are unfrozen and no installer is built.

## 4. Evidence from the audit

### 4.1 Real-image evidence is negative

- The public-leaf pilot produced a whole-raster outline and an empty join list; assembly failed when calibrated scale and page inputs were absent (docs/pilot-first-run.md).
- The mounted-cutting retry is explicitly Blocked in tasks/PILOT-11.md: no outline and no join list were produced.
- These are not edge-case inconveniences. They are direct evidence that the current segmentation path does not satisfy the damaged-fragment goal.

### 4.2 Synthetic evidence is useful but limited

The current ragged synthetic record (docs/ragged-synthetic-demo.md, Measured record) contains four fragments and 12 join hypotheses. It reports recall@1 = 0.25, recall@3 = 0.75, placement RMSE values of approximately 17.69-46.95 mm, and four unplaced report rows. This is a regression fixture, not a successful reconstruction claim.

Real-manuscript accuracy remains blocked by Q-SCI-15. The only tracked file under benchmarks/ is a security-audit comparison, not a broad independent evaluation.

### 4.3 Verification results

| Check | Result |
| --- | --- |
| uv run ruff check . | Passed |
| uv run ruff format --check . | Passed; 296 files |
| uv run mypy src | Passed; 84 source files |
| Focused core tests | 141 passed, 1 skipped |
| Headless prw --help smoke | Passed |
| Full pytest -m "not slow" | 571 passed, 27 failed, 3 skipped, 4 errors, 2 deselected |

Most full-suite failures in the audit sandbox were Qt library loading failures (libglib-2.0.so.0 or libGL.so.1). One model-fetch test expected a zenodo.org network-denial message but received the sandbox proxy denial. Treat the full suite as not green in that environment; do not misreport it as a product pass or as proof of a fetch defect.

## 5. Root-cause diagnosis and required changes

| Finding | Code / record evidence | Required direction |
| --- | --- | --- |
| Damage handling fails closed | segment.py rejects no foreground, multiple components, holes, and degenerate boundaries; PILOT-11 is blocked. | Produce candidate masks/outlines and structured partial results. Preserve damage; never silently merge or fill it. |
| Joining is too weak | pairwise_join.py has no residual cutoff; uses chord lengths, minimum-area rectangles, eight samples, and two orientations per edge pair. | Use multiscale contour, edge-normal, texture, ink, and photometric evidence with calibrated candidate thresholds. |
| Assembly is exponential | assembly_search.py enumerates every nonempty subset of admitted joins and materializes the collection. | Replace with graph pruning, connected components, beam search, branch-and-bound, or constrained optimization. |
| Scores are not scientific probabilities | language.py counts eligible NFC code points; declared_weighted_sum.py applies fixed presentation weights. | Keep channels separate. Use validated features/models and measure false joins and reading quality; never call counts probabilities. |
| HTR evidence is insufficient | Default tests use stubs/synthetic fixtures; recognizer stores no confidence and uses whole-line regions for graphemes. | Evaluate the actual licensed model on labeled real lines; store alternatives and uncertainty honestly. |
| Input model excludes Vesuvius | Classic TIFF only; 8-bit grayscale reduction; rolls, 3D geometry, and multispectral capture are explicit non-goals. | Create a separate chunked volume/surface data path. Do not force CT into the 2D page model. |
| Scope is ahead of validation | cli.py is 3,271 lines and imports 42 internal modules; substantial UI/export/docs exist while real segmentation is blocked. | Cut scope to a headless vertical slice until the evidence gate passes. |

> **SCALE FACT: 20 admitted joins produce 1,048,575 nonempty subsets; 30 produce 1,073,741,823. This is both a runtime and memory blocker. A larger contour budget is not a solution.**

## 6. Target architecture

### 6.1 Mangalia / 2D fragment track

> **Immutable source bytes -> integrity + metadata -> candidate segmentation -> contour/texture/ink descriptors -> top-K join graph -> scalable assembly search -> optional line detection + HTR -> human validation -> auditable export**

- Segmentation returns alternatives with quality and failure information, not one mandatory polygon.
- Matching is recall-oriented at candidate generation, then precision-oriented at ranking. Every admitted candidate remains a hypothesis.
- Assembly uses cycle consistency, soft page constraints, explicit unplaced fragments, and predefined diversity rules.
- Missing scale means pixel-space work or a structured limitation, never fabricated millimetres.
- Language and HTR annotate physically admitted hypotheses; they never create a join that geometry rejected.

### 6.2 Vesuvius / CT-volume track

> **Official rules + baseline -> chunked volume ingest -> surface segmentation -> flattening/unrolling -> ink detection -> line/text recognition -> official-metric evaluation -> valid submission**

Reuse hashing, provenance, append-only review, export verification, and worker patterns. Build new volume, surface, distortion, and ink representations. Start from the official baseline and make one measured improvement at a time.

## 7. Reuse / replace / defer contract

| Reuse | Replace | Defer |
| --- | --- | --- |
| identity.py and canonical content IDs | Threshold-only segmentation | Additional Qt docks and visual polish |
| provenance.py and hash chains | Chord/rectangle-only join scoring | More roadmap and ADR volume without decisions |
| Append-only validation and export verification | Exhaustive subset assembly search | Restoration authoring until the core works |
| Headless CLI and worker protocol | Code-point-count language scoring as a core signal | Packaging until the vertical slice is stable |
| BenchmarkLabel separation and comparison discipline | Whole-image/in-memory processing for CT volumes | Unneeded network/model-fetch work |

## 8. Mangalia execution contract

The following are suggested timeboxes for a go/no-go spike, not promises of completion. The agent must report actual evidence and blockers at each gate.

| Stage | Deliverable | Exit gate |
| --- | --- | --- |
| A. Data + baseline (0-1 day) | Approved sample manifest, hashes, modality, unknown metadata, frozen dev/eval split, baseline measurements. | No unapproved data enters Git/agent context; metrics and resource budgets are declared before tuning. |
| B. Candidate segmentation (1-3 days) | Headless candidate masks/outlines, human correction records, damage fixtures, structured failures. | Representative damaged inputs produce reviewable candidates or explicit partial failures; no silent fabrication. |
| C. Matching + assembly (3-5 days) | Top-K join graph and scalable assembly search with unplaced/gap records. | Measured recall, false-join rate, coverage, runtime, and peak memory on the frozen development set. |
| D. Independent hardening | Held-out evaluation, ablations, non-rigid/gap model only if justified, reproducible export. | Predeclared acceptance thresholds pass without changing labels or tuning on the evaluation set. |

### 8.1 Required damage and missing-data test matrix

| Scenario | Required behavior |
| --- | --- |
| Checksum mismatch | IntegrityFailure; no outline, join, or reading from those bytes. |
| Scale absent or uncertain | Pixel-space result or explicit limitation; no invented millimetre placement. |
| Multiple components | Candidate fragments/regions for review, or a structured failure; never silently merge them. |
| Cracks, holes, erosion, mount | Preserve uncertainty and alternatives; do not invent support or ink. |
| Fragment missing | Record unplaced/gap hypothesis; do not force a complete page. |
| Warp or shrinkage | Use a validated deformation model or state the rigid-model limitation. |
| Contradictory joins | Keep competing hypotheses and mark affected assemblies contested where specified. |
| Unsupported/corrupt input | Visible structured failure with provenance; no empty success. |

## 9. Vesuvius execution contract

- Read the current official rules, data license, track, submission format, and metric before choosing an algorithm. Ask the user for the track/rules link if it is not supplied.
- Produce a valid baseline submission first. A complete baseline beats an ambitious pipeline that cannot submit.
- Use chunked/memory-mapped numerical processing and record voxel spacing, orientation, source hashes, parameters, code, and model versions.
- Measure surface coverage, flattening distortion, ink-detection quality, reading quality, runtime, and memory according to the official track.
- Do not reuse rigid rectangular page geometry, 2D chord matching, or code-point counting as the Vesuvius solution.
- Run one ablation at a time against the official metric and preserve the previous benchmark record.

> **PRIZE DISCIPLINE: Optimize the official metric and submission validity. Never promise prize money, historical recovery, or accuracy that the evidence does not support.**

## 10. Engineering quality gates

- Run uv run ruff check ., uv run ruff format --check ., uv run mypy src, and uv run pytest -m "not slow" after relevant changes.
- Add focused tests for every new damage mode, coordinate-frame rule, migration, and failure path. Use synthetic fixtures in the repository.
- Publish a benchmark comparison for every algorithm change against the previous local record on the same frozen fixture.
- Predeclare K, N, fusion weights, diversity rules, evaluation splits, and resource budgets before scoring the evaluation set.
- Record runtime and peak memory alongside accuracy. A result that cannot finish is not a result.
- Keep expensive work off the UI thread and core use cases headless. Document and approve every new dependency and license.
- Verify exports by recomputing every recorded hash. Keep actor strings omitted by default and respect restriction notes.

## 11. Definition of done

Do not use the word complete until all applicable items below are true and supported by artifacts:

- [ ] An approved Mangalia dataset runs end-to-end through the headless vertical slice, or the blocker is explicitly reported with evidence.
- [ ] The damage/missing-data matrix passes without fabricated pixels, scale, joins, or text.
- [ ] Candidate recall, false-join rate, assembly coverage/placement error, runtime, and peak memory are measured on frozen data.
- [ ] An independent held-out evaluation supports every accuracy claim; synthetic results are labeled as synthetic.
- [ ] Human review preserves alternatives and records decisions without re-typing evidence.
- [ ] Export verification recomputes hashes and preserves epistemic class, text status, and hypothesis labels.
- [ ] Required static checks and relevant tests pass, or every remaining failure is reported with its exact command and cause.
- [ ] Vesuvius has a separate official-rules baseline and valid submission path before advanced work begins.

## 12. Immediate instructions for the next AI agent

- 1. Read AGENTS.md, docs/DATA_MODEL.md, docs/ALGORITHM.md, docs/EVALUATION.md, and this brief before editing.
- 2. Do not begin with UI, export cosmetics, language-score tuning, or more phase tickets. Begin with the data contract and the headless segmentation/matching slice.
- 3. Ask the user for the Mangalia modality and an approved representative sample/manifest. Do not read data/, scans/, real_data/, TIFF sources, or model weights.
- 4. Ask before changing public APIs, project format, privacy policy, or evidence semantics. Record the decision and migration/ADR where required.
- 5. Replace exponential assembly search before scaling the fragment pool. Add performance tests that would fail on the old enumeration.
- 6. Keep a written evidence log: command, dataset hash, code version, parameters, metric, resource use, and unresolved limitations.
- 7. Report blockers and negative results precisely. Never convert a failed run, a top rank, or a human acceptance into historical truth.
- 8. Deliver small reviewed increments with tests and benchmark comparisons. Preserve unrelated user work.

## 13. Decisions the agent must not guess

| Decision | Why it matters |
| --- | --- |
| Mangalia input modality and approved data location | Determines whether the first adapter is 2D imaging, group capture, or something else. |
| Scale, face, and damage metadata available | Determines which measurements and constraints are scientifically permissible. |
| Vesuvius track, current rules, and official metric | Determines the actual objective and submission contract. |
| New dependencies and any schema/API/evidence change | Requires documented license/reason and, where applicable, explicit user approval and migration/ADR. |

## 14. Source references

- Repository: andusch/parchment-reconstruction; audited commit ff48ede on master.
- AGENTS.md; README.md; pyproject.toml; docs/PRD.md; docs/ARCHITECTURE.md; docs/DATA_MODEL.md.
- docs/ALGORITHM.md; docs/EVALUATION.md; docs/ROADMAP.md; docs/OPEN_QUESTIONS.md; docs/RISK_REGISTER.md.
- src/prw/segment.py; src/prw/pairwise_join.py; src/prw/assembly_search.py; src/prw/language.py; src/prw/recognize.py.
- docs/pilot-first-run.md; tasks/PILOT-11.md; docs/ragged-synthetic-demo.md; benchmarks/comparisons/2026-12-02-security-audit-fixes.json.
- Verification commands and results are recorded in section 4.3. No repository files were changed during the audit.

> **FINAL DIRECTIVE: Build the smallest system that can prove itself on damaged evidence. Preserve truthfulness and provenance above all. Scale only after measurement. Ask before crossing API, schema, privacy, or evidence-semantics boundaries.**
