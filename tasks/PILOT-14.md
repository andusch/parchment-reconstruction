# Task ticket

- Status: Active. Andu approved OpenCV, NumPy, and SciPy, multi-fragment sheet splitting as Ticket 2, and a real multi-fragment run as the done gate on 29-30 December 2026.
- Phase: Pilot, after the review window

A **yes** on any stop-and-ask field means the ticket waits until an ADR and an explicit decision exist. Open questions are indexed in [OPEN_QUESTIONS.md](../docs/OPEN_QUESTIONS.md). The glossary is in [DATA_MODEL.md](../docs/DATA_MODEL.md#glossary).

## Title

Split multi-fragment sheet scans into per-fragment outlines, segment large rasters in seconds, and fix the two real-data blockers from [PILOT-13](PILOT-13.md).

## Phase

Pilot. [PILOT-13](PILOT-13.md) added PNG and JPEG ingest and named multi-fragment single-sheet splitting as the next ticket. This ticket is that ticket. It also closes the two blockers its gate run recorded: the `rank --project --skip-failed-mask` `StoreError` and the `prw edge` failure in `source_pixels`.

## Problem

A scan that holds several physical pieces in one frame fails segmentation with `multiple_components`, so multi-piece datasets such as the DARPA puzzle sheet and multi-component RePAIR fragments cannot produce outlines. The pure-Python segmenter needs minutes on canvases above roughly 700 px, so large RePAIR PNGs time out. `rank --project --skip-failed-mask` exits 2 with a `StoreError` because skipped fragment paths are passed as cited sources. `prw edge` without `--pixels-per-mm` fails with `FailedEdgeChord` because the trace compares a millimetre minimum against a `source_pixels` frame.

## User or scientific outcome

An operator runs `prw split-sheet` on one multi-piece scan and gets one deterministic outline per piece, with polarity, minimum area, provenance, optional per-fragment crops, and optional project persistence that records `group_scan` true. Large rasters segment in seconds through a vectorized path that returns byte-identical results. A split sheet flows into bounded ranking, review, export, and export-verify through the crop manifest. Every join and assembly stays a hypothesis.

## Epistemic-class impact

No new class, producer, or text status. A split outline is `interpretation` with producer `machine`, the same class as a segmented outline. `group_scan` records a fact about the capture, not a confidence value. The `fragment_id` citation on the group-scan source row is a documented placeholder, because schema version 4 has no capture-to-fragments link; [Q-PRD-04](../docs/OPEN_QUESTIONS.md#q-prd-04) stays open.

## Stop and ask

- Changes a public API: no. Command names and flags are unfrozen. `prw edge` without a scale pair changes behavior from a structured failure to pixel chords; that fix was explicitly requested and its pinning test is updated in the same change.
- Changes the project format: no. No schema change and no migration. The `group_scan` column already exists. Writing `group_scan` true on a split sheet row was approved explicitly on 29-30 December 2026. The required `fragment_id` column cites the first kept fragment in scan order; Andu chose this on 30 December 2026 with the placeholder documented here and in [ADR-0027](../docs/adr/0027-opencv-sheet-split-fast-segment.md).
- Changes the privacy policy ([SECURITY_AND_PRIVACY.md](../docs/SECURITY_AND_PRIVACY.md)): no.
- Changes evidence semantics (text status, epistemic class, or the meaning of a hypothesis): no new class. The `group_scan` write uses the field as [DATA_MODEL.md](../docs/DATA_MODEL.md#sourceimage) documents it. [Q-PRD-04](../docs/OPEN_QUESTIONS.md#q-prd-04) stays open and is not closed by this ticket.

## Schema impact

None. Schema version 4 is unchanged. No migration and no migration tests are needed.

## Algorithm and benchmark impact

`fragment_outline` stays version `2`. Rasters above 262,144 pixels take a vectorized path in `prw.segment_fast` that returns byte-identical masks, regions, outlines, failure kinds, analysis details, parameter blobs, and run ids; `tests/test_segment_fast.py` proves the equivalence on a synthetic battery with and without each treatment, so no benchmark comparison is published for the fast path and no previous record changes. `sheet_split` version `1` is a new algorithm with no previous local record. No `BenchmarkLabel` row is added or edited. The ragged synthetic demo record is re-measured after the source change per its own rule; its fixtures stay on the pure path, so its outputs are unchanged.

## New dependencies

- `opencv-python-headless` (resolved 5.1.0.95, license Apache-2.0)

Reason: 4-connected component labeling with statistics, external contour tracing, and chessboard distance transforms for large rasters and sheet splitting. NumPy (`>=2`, BSD-3-Clause) was already a dependency. SciPy was approved but is not added; no code path needs it. TIFF decoding stays standard-library under [ADR-0014](../docs/adr/0014-stdlib-lossless-tiff.md); OpenCV analyzes masks, it does not decode images.

## New flags

New command `prw split-sheet IMAGE` with `--foreground-threshold` (required), `--foreground dark|light` (default `light`, the `segment` convention; both real gate datasets needed `light`), `--min-area-px` (default 100), `--label-prefix` (default: the file stem), `--expected`, `--out-dir`, `--project`, and `--code-version` (required). Existing commands gain no flags. `prw edge` without `--pixels-per-mm` now traces in `source_pixels` with a pixel minimum; a nonzero `--minimum-edge-length-mm` without a measured scale exits 2, the same rule the rank pool already applied.

## Acceptance criteria

- [ ] `prw split-sheet` extracts every 4-connected foreground component at or above `--min-area-px` as its own `FragmentOutlineRevision` (producer `machine`, class `interpretation`, deterministic label and id, polygon in `source_pixels`), in both polarities, on TIFF, PNG, and JPEG inputs.
- [ ] The split records one completed `AlgorithmRun` whose envelope carries the source hash, the full parameter blob and its SHA-256, algorithm name and version, the OpenCV version, decoder name and version, and code version. `random_seed` is omitted.
- [ ] With `--project`, one `source_image` row is written with `group_scan` true when the split keeps more than one fragment, and the documented `fragment_id` placeholder; fragments, outlines, frame, run, and status events are persisted and a repeated write keeps the first rows.
- [ ] With `--out-dir`, per-fragment PNG crops and a `manifest.json` are written with exclusive creates; dark-polarity crops are inverted and the manifest records the normalization and the equivalent rank threshold.
- [ ] Rasters above 262,144 pixels segment through the vectorized path in seconds with byte-identical results; `tests/test_segment_fast.py` pins the equivalence and a 1600x1600 raster finishes well under 5 seconds.
- [ ] `rank --project --skip-failed-mask` exits 0 on a mixed pool, reports each skipped fragment, and stores only the kept sources.
- [ ] `prw edge` without `--pixels-per-mm` exits 0 with `ChordEdges` in `source_pixels`.
- [ ] Synthetic CLI tests cover a six-piece sheet in both polarities through split, rank, decide, export, and export-verify, a mixed skip pool, and pixel-space edge.
- [ ] A real multi-fragment run is recorded with commands, fragment count, runtime, and output: `prw split-sheet` on the DARPA puzzle sheet plus bounded rank on a subset, and `prw segment` plus `rank --project --skip-failed-mask` on a real RePAIR 2D PNG pool with fragments above 700 px.

## Tests

Synthetic fixtures only, through the real CLI entry point (`python -m prw.cli`) and in-process module calls. New files: `tests/test_segment_fast.py` (equivalence battery, forced-path run-id equality, dispatch bound, runtime bound), `tests/test_sheet_split.py` (module units), `tests/test_split_sheet_e2e.py` (CLI pipeline). Updated: `tests/test_cli.py` (command inventory; the edge test now pins pixel chords instead of the removed failure), `tests/test_solver_imports.py` (`prw.sheet_split` joins the import-graph walk). No read of `data/`, `scans/`, `real_data/`, or model weights.

## Provenance effects

Every derived artifact keeps its envelope. Split outlines cite the one split run; the run envelope records `opencv_version` inside the parameter blob. The segment fast path adds no parameter, because its results are byte-identical to the pure path; the producing code is identified by `code_version`. Crop files are derivatives: the manifest cites the source hash, the run id, the decoder, and the normalization. Decode and ingest failures return a staged `SheetSplitInputFailure` with an envelope; a checksum mismatch returns `IntegrityFailure` before any run exists; a split that keeps no component records a failed run under its own id with `attempt_id`.

## Non-goals

- No matcher or assembly algorithm rewrite. Ranking uses the existing pairwise path on the crop files.
- No `prw rank --sheet` convenience command in this ticket. The crop manifest is the sanctioned pipe into `rank --project --max-candidates-per-pair K`; a direct sheet-to-rank command is a follow-up.
- No accuracy claim on real images. [Q-SCI-15](../docs/OPEN_QUESTIONS.md#q-sci-15) stays open. Rank 1 stays a hypothesis.
- The HTR and line commands remain TIFF-only.
- A crop of a piece with enclosed background can fail re-segmentation downstream with `hole`; the split itself records the external contour and the enclosed-background count. No hole filling is invented.
- The agent downloads only the approved DARPA puzzle sheet, keeps it outside the repo, and never commits it. The RePAIR data stays at its existing outside root.

## Open questions this depends on

[Q-PRD-04](../docs/OPEN_QUESTIONS.md#q-prd-04) stays open; this ticket records `group_scan` as the data model documents it and does not decide group-scan ingest policy. [Q-ENG-05](../docs/OPEN_QUESTIONS.md#q-eng-05) stays closed by [ADR-0014](../docs/adr/0014-stdlib-lossless-tiff.md) for TIFF decoding; [ADR-0027](../docs/adr/0027-opencv-sheet-split-fast-segment.md) decides the OpenCV analysis use separately. [Q-SCI-15](../docs/OPEN_QUESTIONS.md#q-sci-15) stays open.
