# Sheet split and fast segment gate runs

- Status: Working note. Operator runs of [PILOT-14](../tasks/PILOT-14.md) on real data.
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.
- Run: 30 December 2026, checkout `5296afe30c2f2200859e113bf775f0e1ae2ccb0b` (branch `pilot-sheet-split-fast-segment`). Commands below were run with `--code-version 5296afe`, the short form of that checkout. Command names and flags are unfrozen.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)

This note records the real-data done gate for multi-fragment sheet splitting and fast segmentation: a DARPA shredder sheet through verify, split-sheet, bounded rank, decide, export, and export-verify, and a RePAIR 2D PNG pool through segment, split-sheet, and `rank --project --skip-failed-mask`. Every join in a `physical_join_order` is a hypothesis. It is not historical truth.

## Sources and licenses

DARPA sheet: `puzzle_small.tif` from `github.com/dchaplinsky/unshred`, cloned shallow on 30 December 2026 under the explicit download approval, kept outside the repo at `$UNSHRED` (`${TMPDIR:-/tmp}/unshred-darpa`), never committed. The unshred repo license is MIT (code). The repo README states the image is a cropped version of task #1 of the DARPA Shredder Challenge and points to the retired DARPA archive for originals; no separate image license is stated in the repo. The file is 1204 by 1089 px, RGB, uncompressed classic TIFF, sha256 `51c57f1a8a6e48c7b0020ce4dee293a2841f0455001010e0dc9370ddc6c869d4`. It is the only puzzle file in the unshred repository. The full `puzzle.tif` the README references is not in that repository, so this run covers the cropped sheet (22 strips), not the roughly 455-strip original.

RePAIR: the same source as [pilot-repair-2d-png.md](pilot-repair-2d-png.md): RePAIR 2D `OPEN_DISCOVERY`, Zenodo record 15800029, IIT custom RePAIR license (scientific and cultural use, non-commercial, no redistribution), sidecar and license text outside the repo at `$REPAIR` (`${TMPDIR:-/tmp}/prw-repair-2d`). `$SRC` below is `$REPAIR/extracted/OPEN_DISCOVERY`. Solver code paths never read `data.json`. No 2D_SOLVED group was present locally; only `OPEN_DISCOVERY` is extracted.

## DARPA sheet run

Commands, in order (`$UNSHRED` and `$CODE` as above; the rank line repeats `--image LABEL PATH` for each of the 22 crops listed in the manifest):

```
prw verify $UNSHRED/src/puzzle_small.tif
prw split-sheet $UNSHRED/src/puzzle_small.tif --foreground-threshold 160 --foreground light --min-area-px 2000 --code-version $CODE --out-dir /tmp/prw-darpa/crops
prw project init /tmp/prw-darpa/project2
prw rank --image puzzle_small-0001 /tmp/prw-darpa/crops/puzzle_small-0001.png ... --foreground-threshold 160 --code-version $CODE --skip-failed-mask --max-candidates-per-pair 4 --project /tmp/prw-darpa/project2
prw decide --project /tmp/prw-darpa/project2 --target <join uuid> --decision defer
prw export --project /tmp/prw-darpa/project2 --out /tmp/prw-darpa/bundle --type audit
prw export-verify /tmp/prw-darpa/bundle
prw project verify /tmp/prw-darpa/project2
```

The sheet shows yellow handwritten strips on a pink scanner background. In grayscale the strips are bright and the background mid-dark, so the split ran with `--foreground light`. The dark ink on each strip becomes enclosed background, which the split counts and whose external contours ignore.

| Step | Exit | Seconds | Record |
| --- | --- | --- | --- |
| verify | 0 | 0.15 | `VerifiedBytes`, media_type image/tiff, sha256 above |
| split-sheet | 0 | 0.41 | `SheetSplit`, 22 fragments of 156 components, 134 excluded below min area, 0 degenerate, 484 enclosed background regions, decoder `lossless_tiff` 1, peak RSS about 100 MiB |
| rank --project --skip-failed-mask --max-candidates-per-pair 4 (22 crops) | 0 | 0.98 | 20 `SkippedFragment` records (18 `multiple_components`, 2 `hole`), then `physical_join_order` with hypothesis_count 4 from the 2 kept crops |
| decide defer | 0 | 0.15 | `ValidationDecision` |
| export --type audit | 0 | 0.15 | `Export` |
| export-verify | 0 | 0.14 | ok true |
| project verify | 0 | 0.14 | ok true, original_count 2 |

The 22 outlines are the 22 visible strips, with areas 2410 to 30602 px. The rank pool kept only 2 crops: 18 crops re-segment with `multiple_components` because neighboring strips intrude into a bounding-box crop on this dense sheet, and 2 fail with `hole` because the ink is enclosed. The skip path reported every skipped fragment and stored only the kept sources, which is the [PILOT-13](PILOT-13.md) blocker fixed here. The split outlines themselves are correct for all 22 strips; ranking directly from stored outlines, without re-segmenting crops, is the recorded follow-up.

## RePAIR 2D PNG run

Per-fragment `prw segment LABEL $SRC/LABEL/LABEL.png --foreground-threshold 32 --code-version $CODE` on a 13-fragment pool:

| Fragment | Size | Exit | Seconds | Result |
| --- | --- | --- | --- | --- |
| RPf_00577 | 6288x6288 | 0 | 0.52 | outline, 342 vertices |
| RPf_00696 | 168x168 | 0 | 0.17 | outline, 267 vertices |
| RPf_00694 | 240x240 | 0 | 0.17 | outline, 272 vertices |
| RPf_00682 | 260x260 | 0 | 0.17 | outline, 342 vertices |
| RPf_00683 | 220x220 | 0 | 0.18 | outline, 339 vertices |
| RPf_00894 | 408x408 | 0 | 0.21 | outline, 536 vertices |
| RPf_00914 | 360x360 | 0 | 0.22 | outline, 372 vertices |
| RPf_00579 | 6483x6483 | 1 | 0.53 | `multiple_components` (2) |
| RPf_00794 | 3249x3249 | 1 | 0.26 | `multiple_components` (8) |
| RPf_00938 | 2470x2470 | 1 | 0.21 | `hole` |
| RPf_00686 | small | 1 | 0.23 | `multiple_components` |
| RPf_00893 | small | 1 | 0.17 | `multiple_components` |
| RPf_00895 | small | 1 | 0.19 | `multiple_components` |

The 6483x6483 and 6288x6288 fragments previously timed out under the pure-Python segmenter ([pilot-repair-2d-png.md](pilot-repair-2d-png.md) Limitations). They now finish in about half a second each. Peak RSS for one 6483x6483 segment was about 1.4 GiB, dominated by the int32 label arrays.

`prw split-sheet $SRC/RPf_00579/RPf_00579.png --foreground-threshold 32 --foreground light --min-area-px 1000 --code-version $CODE --out-dir ...` on the 6483x6483 fragment: exit 0 in 0.53 s, `SheetSplit` with 1 kept fragment of 2 components (the second is below the 1000 px minimum), 11 enclosed background regions. The kept outline has 192 vertices at bounds `[8, 3206, 132, 3298]`, area 7185 px.

Pool rank, then review and export:

```
prw project init /tmp/prw-repair-gate/project
prw rank --image RPf_00577 $SRC/RPf_00577/RPf_00577.png ... (13 images) --foreground-threshold 32 --code-version $CODE --skip-failed-mask --max-candidates-per-pair 4 --project /tmp/prw-repair-gate/project
prw decide --project /tmp/prw-repair-gate/project --target <join uuid> --decision defer
prw export --project /tmp/prw-repair-gate/project --out /tmp/prw-repair-gate/bundle --type audit
prw export-verify /tmp/prw-repair-gate/bundle
prw project verify /tmp/prw-repair-gate/project
```

| Step | Exit | Seconds | Record |
| --- | --- | --- | --- |
| rank --project --skip-failed-mask --max-candidates-per-pair 4 (13 images) | 0 | 17.16 | 6 `SkippedFragment` (5 `multiple_components`, 1 `hole`), then `physical_join_order` with hypothesis_count 84 from the 7 kept fragments |
| decide defer | 0 | 0.15 | `ValidationDecision` |
| export --type audit | 0 | 0.15 | `Export` |
| export-verify | 0 | 0.14 | ok true |
| project verify | 0 | 0.14 | ok true, original_count 7 |

The largest observed peak RSS across the gate driver's children was about 2.5 GiB, from the 6483x6483 decode inside the rank pool build.

## Limitations

- The DARPA file in the approved repo is the cropped task #1 sheet (22 strips), not the roughly 455-strip `puzzle.tif`. The full file is not in the repo; the README points to the retired DARPA archive. A run on the full sheet needs the operator to supply that file.
- Bounding-box crops on a dense sheet include neighboring pieces: 18 of 22 DARPA crops re-segment with `multiple_components` and 2 with `hole` (enclosed ink). The split outlines are correct; ranking from stored outlines instead of re-segmented crops is the follow-up command.
- Peak memory on a 42-megapixel fragment is about 1.4 GiB per segment, from the int32 component label arrays. Larger sheets need either more memory or a label-dtype reduction, which this ticket did not change.
- Both real datasets needed `--foreground light`; the default is `light`, matching the `segment` convention.
- No accuracy claim follows from these runs. [Q-SCI-15](OPEN_QUESTIONS.md#q-sci-15) stays open, and every join above is a hypothesis.
