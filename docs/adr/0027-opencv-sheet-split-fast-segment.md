# ADR 0027: OpenCV analysis for large rasters and multi-fragment sheet splitting

- Status: Accepted
- Date: 2026-12-30

## Context

Multi-piece scans fail `fragment_outline` with `multiple_components`, so no outline exists for a sheet that holds several physical pieces. The pure-Python segmenter needs minutes above roughly 700 px, so large RePAIR PNGs time out. The [PILOT-13](../tasks/PILOT-13.md) gate also recorded two blockers: `rank --project --skip-failed-mask` exits 2 with a `StoreError` from `_store_cited_originals`, and `prw edge` without `--pixels-per-mm` fails with `FailedEdgeChord` because the trace passes a millimetre minimum against a `source_pixels` frame. Andu approved OpenCV, NumPy, and SciPy, sheet splitting as Ticket 2, and a real multi-fragment run as the done gate on 29-30 December 2026. [ADR-0014](0014-stdlib-lossless-tiff.md) remains in force for TIFF decoding; this record decides analysis, not decoding.

## Decision

- `pyproject.toml` adds `opencv-python-headless` (resolved 5.1.0.95, license Apache-2.0). The reason is 4-connected component labeling with statistics, external contour tracing, and chessboard distance transforms. OpenCV analyzes masks; decoders are unchanged. SciPy was approved but is not added.
- `prw.segment` dispatches rasters above 262,144 pixels to `prw.segment_fast`. The fast path vectorizes the full-raster scans with NumPy and OpenCV and reuses the shared Moore boundary walk in `prw.segment_common`, so masks, regions, outlines, failure kinds, analysis details, parameter blobs, and run ids are byte-identical to the pure path. `tests/test_segment_fast.py` proves the equivalence on a synthetic battery with and without each treatment and pins a 1600x1600 raster well under 5 seconds. The parameter blob gains no key, because the results are identical; `code_version` identifies the producing code. `fragment_outline` stays version `2` and no benchmark record changes.
- A new module `prw.sheet_split` implements algorithm `sheet_split` version `1`. It accepts TIFF, PNG, and JPEG through the existing ingest and decoder dispatch, thresholds with an explicit polarity (`dark` marks samples below the threshold, `light` marks samples at or above it), finds 4-connected components with `cv2.connectedComponentsWithStats`, and emits one `FragmentOutlineRevision` per component at or above `min_component_area_px` (default 100), traced with `cv2.findContours` (`RETR_EXTERNAL`, `CHAIN_APPROX_SIMPLE`) in the sheet's one `source_pixels` frame. Labels are `<prefix>-NNNN` in scan order, so ids are deterministic. One completed run groups the sheet; its envelope records the source hash, the full parameter blob with the OpenCV version, algorithm name and version, decoder name and version, and code version. `random_seed` is omitted. Excluded components are counted, never silently dropped. Enclosed background is counted and does not fail the split.
- `prw split-sheet` exposes the split with `--foreground-threshold`, `--foreground dark|light` (default `light`, the `segment` convention), `--min-area-px`, `--label-prefix`, `--expected`, `--out-dir`, `--project`, and `--code-version`. `--out-dir` writes per-fragment PNG crops and a manifest with exclusive creates; dark-polarity crops are inverted so the piece is bright for the rank pool, and the manifest records the normalization and the equivalent rank threshold. The source sheet is never modified.
- With `--project`, one `source_image` row is written, with `group_scan` true when the split keeps more than one fragment, as [DATA_MODEL.md](../DATA_MODEL.md#sourceimage) defines the field. Schema version 4 has no capture-to-fragments link and `fragment_id` is required, so the row cites the first kept fragment in scan order. Andu chose this on 30 December 2026. The citation is a documented placeholder, not a claim that the capture belongs to that fragment alone. [Q-PRD-04](../OPEN_QUESTIONS.md#q-prd-04) stays open.
- `rank --project --skip-failed-mask` passes only the kept fragments' paths to `write_review_session` and `write_source_images`, so a skipped fragment no longer reaches the cited-hash check. Skipped fragments are still reported as `SkippedFragment` records.
- `prw edge` without `--pixels-per-mm` traces with `minimum_edge_length_px` 0 in `source_pixels`; a nonzero `--minimum-edge-length-mm` without a measured scale exits 2, the rule the rank pool already applied. The pinning test in `tests/test_cli.py` is updated in the same change because it pinned the removed failure.

## Consequences

- Large rasters segment in seconds with unchanged run ids, so no benchmark comparison is published for the fast path and no previous local record changes. `sheet_split` is a new algorithm with no previous local record. No `BenchmarkLabel` row is added or edited.
- A split sheet flows into bounded ranking through the crop manifest and `rank --image ... --project --max-candidates-per-pair K`. A direct `rank --sheet` command is a follow-up, not part of this record.
- A crop of a piece with enclosed background can fail re-segmentation downstream with `hole`. The split records the external contour and the enclosed-background count; no hole filling is invented.
- The group-scan `fragment_id` placeholder limits what the source row can express until a schema decision adds a capture-to-fragments link. [Q-PRD-04](../OPEN_QUESTIONS.md#q-prd-04) stays open.
- [Q-ENG-05](../OPEN_QUESTIONS.md#q-eng-05) stays closed for TIFF decoding. This record does not reopen it.
- No accuracy claim follows. [Q-SCI-15](../OPEN_QUESTIONS.md#q-sci-15) stays open.
- The approval and the done gate are recorded in [PILOT-14](../../tasks/PILOT-14.md), dated 29-30 December 2026.

## Related

- [ADR 0014](0014-stdlib-lossless-tiff.md)
- [ADR 0026](0026-png-jpeg-ingest.md)
- [ADR 0007](0007-project-persistence.md)
- [DATA_MODEL.md](../DATA_MODEL.md#sourceimage)
- [PILOT-14](../../tasks/PILOT-14.md)
- [PILOT-13](../../tasks/PILOT-13.md)
