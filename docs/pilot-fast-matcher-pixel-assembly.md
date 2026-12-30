# Fast matcher, pixel-space assembly, and renderer: real-data gate runs

- Status: Working note. Operator runs of [PILOT-15](../tasks/PILOT-15.md) on real data.
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.
- Run: 30 December 2026, branch `feat/fast-matcher-pixel-assembly`.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)
- Decision record: [ADR-0029](adr/0029-fast-matcher-pixel-assembly.md)

This note records the real-data done gate for the vectorized multi-fragment
matcher (`pairwise_rigid_join` version 6), pixel-space assembly
(`rigid_assembly_search_pixel` version 1), and the composite renderer
(`prw render-assembly`). Every join and assembly is a hypothesis. No
accuracy claim follows; [Q-SCI-15](OPEN_QUESTIONS.md#q-sci-15) stays open.

## Sources and licenses

DARPA sheet: `puzzle_small.tif` from `github.com/dchaplinsky/unshred`, kept
outside the repo at `$UNSHRED` (`${TMPDIR:-/tmp}/unshred-darpa`), never
committed. The file is 1204 by 1089 px, RGB, uncompressed classic TIFF,
sha256 `51c57f1a8a6e48c7b0020ce4dee293a2841f0455001010e0dc9370ddc6c869d4`.
It is the cropped task #1 sheet (22 strips), not the roughly 455-strip
original. See [pilot-sheet-split.md](pilot-sheet-split.md) for the full
provenance note.

RePAIR: Zenodo record 15800029, IIT custom RePAIR license (scientific and
cultural use, non-commercial, no redistribution). The 2D_SOLVED download was
attempted repeatedly on 30 December 2026 and failed each time (Zenodo
returned HTTP 429 Too Many Requests, then connection timeouts). Only
2D_OPEN_DISCOVERY was available locally. The RePAIR 2D_SOLVED real-data gate
is therefore **not completed** in this run; see Limitations.

## DARPA sheet run (22 strips)

Commands, in order (`$UNSHRED` as above; `$CODE` is the short checkout hash;
the project is fresh):

```
prw project init /tmp/prw-darpa-v6/project
prw rank --sheet $UNSHRED/src/puzzle_small.tif \
  --foreground-threshold 160 --foreground light --min-area-px 2000 \
  --matcher v6 --code-version $CODE --project /tmp/prw-darpa-v6/project
prw assemble --project /tmp/prw-darpa-v6/project --pixel-space \
  --min-width-px 0 --max-width-px 1204 \
  --min-height-px 0 --max-height-px 1089 --code-version $CODE
prw render-assembly --project /tmp/prw-darpa-v6/project \
  --out /tmp/prw-darpa-v6/preview.png
prw export --project /tmp/prw-darpa-v6/project \
  --out /tmp/prw-darpa-v6/bundle --type audit
prw export-verify /tmp/prw-darpa-v6/bundle
```

| Step | Exit | Seconds | Record |
| --- | --- | --- | --- |
| rank --sheet --matcher v6 | 0 | 2.61 | `physical_join_order`, `hypothesis_count` 924, `length_unit` `px` |
| assemble --pixel-space | 0 | 0.30 | `pixel_assembly_order`, 1 assembly, 22 placed / 0 unplaced, 924 joins, `length_unit` `px`, `calibration` `absent` |
| render-assembly | 0 | 0.52 | `AssemblyRender`, canvas 1212x1060 RGB PNG, 22 fragments, `ground_truth_drawn` false |
| export --type audit | 0 | 0.26 | `Export` |
| export-verify | 0 | 0.15 | `ExportVerify`, `ok` true, all hashes match |

The v4 baseline on the same sheet was 155.49 s ([pilot-sheet-split.md](pilot-sheet-split.md),
checkout `88d1fa9`). The v6 matcher runs in 2.61 s, a **59x speedup**, well
under the 15 s target. Both produce 924 stored join hypotheses (231 fragment
pairs times the 4-candidate cap).

The pixel-space assembly places all 22 strips at their observed scanned
positions (the same-frame case: every outline cites the sheet's single
`source_pixels` frame, so the scan already positions the fragments). The
`calibration_observation` and `calibration_transform` export files are empty
(0 bytes): no millimetre scale was invented. The assembly score is the sum of
signed join contributions over the 924 admitted joins.

The rendered preview (`/tmp/prw-darpa-v6/preview.png`, outside the repo) is a
1212x1060 RGB PNG compositing all 22 strips at their assembled poses. It is a
visual inspection aid, not a claim that the reconstruction is historically
correct.

## Synthetic gate

`tests/test_pixel_assembly_e2e.py` runs the full pipeline on a synthetic
four-piece sheet through the real CLI: `rank --sheet --matcher v6 --project`
-> `assemble --project --pixel-space` -> `render-assembly` -> `decide` ->
`export` -> `export-verify`. It also proves that `assemble --project` without
`--pixel-space` still reports `MissingScale`, that `--pixel-space` refuses
missing pixel bounds, and that `--matcher` defaults to `v4`. All four tests
pass.

## Limitations

- **RePAIR 2D_SOLVED was not downloaded.** Zenodo returned HTTP 429 and then
  connection timeouts on every attempt on 30 December 2026. The RePAIR
  real-data gate (pose-aware recall@K, false-join rate, placement error on a
  group with ground-truth transforms) is not completed. The operator can
  retry the download and run the same pipeline.
- The v6 matcher's coarse-to-fine descriptor gate shortlists edge pairs by
  turning-angle similarity. On sheet-split output, `edge_chord` produces many
  tiny two-point chord edges, most of which are featureless (straight), so
  many joins score at the weak-evidence ceiling (`-ln(2)`). The matcher is
  most effective when edges are longer contour arcs (as in the v5 synthetic
  fixtures). A follow-up could group consecutive chords into longer arcs
  before matching.
- The same-frame assembly path places fragments at their observed scanned
  positions rather than composing join poses. This is geometrically honest
  for sheet splits (the scan already positions the pieces) but means the
  assembly does not independently verify the join poses for same-frame
  fragments. Cross-frame assembly (fragments from separate scans) uses
  maximum-spanning-tree pose composition with pixel-space overlap checking.
- The `page_frame` table's mm-suffixed columns hold pixel bounds for a
  pixel-space page frame. The cited coordinate frame's `unit` (`px`) and the
  parameter blob's `length_unit` (`px`) are the authoritative indicators.
  This is recorded in [ADR-0029](adr/0029-fast-matcher-pixel-assembly.md).
- SciPy was approved but not added: its binary wheel fails to load on the
  development macOS (malformed Mach-O in `_spropack.cpython-312-darwin.so`,
  reproduced after clean reinstall). NumPy broadcasting covers the
  descriptor-distance computation.
- No accuracy claim follows from these runs. Every join and assembly is a
  hypothesis. [Q-SCI-15](OPEN_QUESTIONS.md#q-sci-15) stays open.
