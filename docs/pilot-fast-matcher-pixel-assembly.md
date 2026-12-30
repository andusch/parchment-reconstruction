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
cultural use, non-commercial, no redistribution). The full 2D_SOLVED.zip
(1.08 GB) could not be downloaded completely: Zenodo rate-limited every
attempt (HTTP 429) and reset connections during transfer. A 270 MB partial
download was recovered by scanning local file headers and incrementally
decompressing entries with data descriptors, yielding 306 complete files
covering multiple puzzle groups with `data.json` ground truth (fragment
`pixel_position` and `adjacency` pairs). All RePAIR data stays outside the
repo at `${TMPDIR:-/tmp}/prw-repair-2d`, never committed. Ground-truth
`data.json` is read only by the evaluation script, never by solver code.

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

## RePAIR 2D_SOLVED run (recovered partial download)

Group `puzzle_0000004_RP_group_4` (6 fragments, 5 ground-truth adjacent
pairs from `data.json`). Fragments are RGBA PNGs (1572x1572) with transparent
backgrounds; each was cropped to its alpha bounding box, composited onto
white, and placed on a grid canvas (NOT ground-truth positions) so
`rank --sheet` could split and rank them in one shared `source_pixels` frame.

Commands (abbreviated; `$GROUP` is the group directory, `$CODE` the short
checkout hash):

```
prw project init /tmp/prw-repair-solved-gate/project_$GROUP
prw rank --sheet /tmp/prw-repair-solved-gate/${GROUP}_grid.png \
  --foreground-threshold 200 --foreground dark --min-area-px 5000 \
  --matcher v6 --code-version $CODE --project /tmp/prw-repair-solved-gate/project_$GROUP
prw assemble --project /tmp/prw-repair-solved-gate/project_$GROUP --pixel-space \
  --min-width-px 0 --max-width-px 5000 --min-height-px 0 --max-height-px 3000 \
  --code-version $CODE
prw render-assembly --project /tmp/prw-repair-solved-gate/project_$GROUP \
  --out /tmp/prw-repair-solved-gate/preview_${GROUP}_grid.png
prw export --project /tmp/prw-repair-solved-gate/project_$GROUP \
  --out /tmp/prw-repair-solved-gate/bundle_$GROUP --type audit
prw export-verify /tmp/prw-repair-solved-gate/bundle_$GROUP
```

| Step | Exit | Seconds | Record |
| --- | --- | --- | --- |
| rank --sheet --matcher v6 | 0 | 3.78 | `physical_join_order`, 144 hypotheses, 6 fragments |
| assemble --pixel-space | 0 | 0.25 | `pixel_assembly_order`, 1 assembly, `length_unit` `px`, `calibration` `absent` |
| render-assembly | 0 | 1.66 | `AssemblyRender`, 3896x2023 RGB PNG, `ground_truth_drawn` false |
| export --type audit | 0 | 0.23 | `Export` |
| export-verify | 0 | 0.16 | `ExportVerify`, `ok` true |

Total pipeline: 6.25 s.

**Join metrics against ground-truth adjacency** (5 possible pairs among 6
ranked fragments; sheet-split labels mapped to original fragment stems by
scan order):

| K | Recall@K | False-join rate@K | TP | FP |
| --- | --- | --- | --- | --- |
| 1 | 0.00 | 1.00 | 0 | 1 |
| 3 | 0.20 | 0.67 | 1 | 2 |
| 5 | 0.40 | 0.60 | 2 | 3 |
| 10 | 1.00 | 0.40 | 6 | 4 |
| 20 | 1.00 | 0.60 | 8 | 12 |

**Cross-frame runs** (each fragment as a separate `--image` pool entry, its
own `source_pixels` frame) on three groups:

| Group | Fragments ranked | Recall@1 | Recall@5 | Recall@10 | Assemblies |
| --- | --- | --- | --- | --- | --- |
| puzzle_0000002_RP_group_2 | 5/7 | 0.00 | 0.20 | 1.00 | 0 (pose overlap) |
| puzzle_0000004_RP_group_4 | 5/6 | 0.25 | 1.00 | 1.00 | 0 (pose overlap) |
| puzzle_0000007_RP_group_7 | 4/6 | 0.00 | 0.00 | 1.00 | 0 (pose overlap) |

Some fragments fail segmentation with `hole` (tiny enclosed background
regions in the RGBA data); `--enclosed-background-treatment
fill_without_4_interior` recovers most of them.

## Limitations

- **The full 2D_SOLVED.zip (1.08 GB) was not downloaded.** Zenodo
  rate-limited every attempt (HTTP 429) and reset connections during
  transfer. 306 files were recovered from a 270 MB partial download by
  scanning local file headers and incrementally decompressing entries with
  data descriptors. The recovered groups are a subset of the full dataset.
- **Matcher top-1 precision is poor on complex irregular fragments.**
  Recall@10 reaches 1.0 on every group tested (all ground-truth adjacent
  pairs appear in the top 10 joins), but recall@1 is 0.0-0.25: the
  highest-scoring join is usually a false positive. The turning-angle
  descriptor shortlist cannot discriminate well when `edge_chord` produces
  many tiny two-point chord edges that are all featureless (straight). A
  follow-up should group consecutive chords into longer contour arcs before
  matching, or match full outline contours with sliding-window alignment.
- **Cross-frame pose composition produces overlapping assemblies.** When
  fragments come from separate scans (each with its own `source_pixels`
  frame), the maximum-spanning-tree pose composition uses the highest-scoring
  joins, which are often false positives. The composed poses stack fragments
  and the overlap check rejects the assembly. The same-frame path (sheet
  split) works because the scan already positions the fragments. Improving
  cross-frame assembly requires either better join poses or a search over
  multiple spanning trees scored by overlap.
- Some RePAIR RGBA fragments fail segmentation with `hole` (tiny enclosed
  background regions); `--enclosed-background-treatment
  fill_without_4_interior` recovers most but not all.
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
