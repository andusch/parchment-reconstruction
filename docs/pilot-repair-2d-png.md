# RePAIR 2D PNG gate run

- Status: Working note. One operator run of the PNG path in [ADR-0026](adr/0026-png-jpeg-ingest.md).
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done.
- Run: 30 December 2026, checkout `25105656869dc541556125b9733e7bd1221893e0` (branch `pilot-png-jpeg-ingest`). Command names and flags are unfrozen.
- Glossary: [DATA_MODEL.md](DATA_MODEL.md#glossary)

This note records the real-data gate for PNG ingest: a multi-fragment RePAIR 2D group run through verify, segment, rank, decide, assemble, export, and export-verify. Every join in a `physical_join_order` is a hypothesis. It is not historical truth.

## Source and license

The dataset is the RePAIR 2D `OPEN_DISCOVERY` split, Zenodo record 15800029. The zip sha256 is `bd6fdb70805c98097d5a303d66c6a203b9b20acef58648ba99e45b24c1e95edb`. The license is the IIT custom RePAIR license (scientific and cultural use, non-commercial, no redistribution). The license text and the per-file hashes sit in a sidecar outside the repo. The download was approved explicitly on 30 December 2026 under the no-network rule.

The data stayed outside the clone at `$REPAIR` below, which was `${TMPDIR:-/tmp}/prw-repair-2d` on the run machine. It was never under `data/`, `scans/`, or `real_data/`. [`.gitignore`](../.gitignore) ignores `*.png`, `*.jpg`, and `*.jpeg`. Each of the 62 groups holds one RGBA PNG plus a `data.json` ground-truth file. Solver code paths never read `data.json`.

## First pass at threshold 64

Six fragments: RPf_00696, RPf_00893, RPf_00694, RPf_00682, RPf_00683, RPf_00895.

- verify: 6 of 6 exit 0, `VerifiedBytes` with `media_type` image/png.
- segment: 1 of 6 exit 0. Only RPf_00694 produced a `FragmentOutlineRevision`. RPf_00696 and RPf_00683 failed with kind `hole`. RPf_00893, RPf_00682, and RPf_00895 failed with kind `multiple_components`. The failure envelopes carry the full candidate-region analysis.
- rank --project on that pool: exit 1. The pool stops on the first failed mask, by design.
- rank --project --skip-failed-mask: exit 2, `StoreError` from `_store_cited_originals` in rank_project.py. Skipped fragment paths are passed as sources but their hashes are not cited by the session. This bug is pre-existing and format-independent. It is not fixed in this change.
- assemble --project: exit 1, `MissingScale`. The project has no measured scale, and scale is never derived from header PPI, catalogue sizes, or defaults.

## Probe of 22 small fragments

Every fragment at most 700 px on a side was probed at threshold 64, at threshold 32, and at threshold 64 with interior-hole filling.

- At threshold 32, 11 segment cleanly: RPf_00682, RPf_00683, RPf_00694, RPf_00696, RPf_00773, RPf_00781, RPf_00830, RPf_00834, RPf_00894, RPf_00911, RPf_00914.
- Hole failures at threshold 64 clear with interior-hole filling, for example RPf_00696, RPf_00827, RPf_00909.
- 8 fail `multiple_components` in every configuration: RPf_00686, RPf_00709, RPf_00710, RPf_00711, RPf_00791, RPf_00893, RPf_00895, RPf_00910. These are the Ticket 2 cases.

## Working group at threshold 32

Six fragments that segment at threshold 32: RPf_00696, RPf_00694, RPf_00682, RPf_00683, RPf_00894, RPf_00914. Sizes run 168 to 408 px on a side, all square, all `color_space` RGBAlpha. Commands below use `$REPAIR` for the outside root and `$SRC` for `$REPAIR/extracted/OPEN_DISCOVERY`. The project lived at `$REPAIR/gate2/project` and the export bundle at `$REPAIR/gate2/bundle`.

```
prw verify $SRC/RPf_00696/RPf_00696.png --expected sha256:<recorded hash>   # repeated per fragment
prw segment $SRC/RPf_00696/RPf_00696.png --label RPf_00696 --foreground-threshold 32 --code-version 25105656869dc541556125b9733e7bd1221893e0   # repeated per fragment
prw project init $REPAIR/gate2/project
prw rank --image RPf_00696 $SRC/RPf_00696/RPf_00696.png --image RPf_00694 $SRC/RPf_00694/RPf_00694.png --image RPf_00682 $SRC/RPf_00682/RPf_00682.png --image RPf_00683 $SRC/RPf_00683/RPf_00683.png --image RPf_00894 $SRC/RPf_00894/RPf_00894.png --image RPf_00914 $SRC/RPf_00914/RPf_00914.png --foreground-threshold 32 --code-version 25105656869dc541556125b9733e7bd1221893e0 --max-candidates-per-pair 4 --project $REPAIR/gate2/project
prw project info $REPAIR/gate2/project --decisions
prw decide --project $REPAIR/gate2/project --target <join uuid> --decision defer
prw assemble --project $REPAIR/gate2/project --code-version 25105656869dc541556125b9733e7bd1221893e0 --n 2 --translation-tolerance-mm 1 --rotation-tolerance-radians 1 --min-width-mm 0 --max-width-mm 1000 --min-height-mm 0 --max-height-mm 1000
prw export --project $REPAIR/gate2/project --out $REPAIR/gate2/bundle --type audit
prw export-verify $REPAIR/gate2/bundle
prw project verify $REPAIR/gate2/project
```

Results, in order:

| Step | Exit | Seconds | Record |
| --- | --- | --- | --- |
| verify, 6 fragments | 0 each | 0.13 to 0.15 each | `VerifiedBytes`, media_type image/png, expected hash matched |
| segment, 6 fragments | 0 each | 0.17 to 0.24 each | `FragmentOutlineRevision`, decoder pillow 13.0.0, polygon vertices 267, 272, 342, 339, 536, 372 |
| project init | 0 | 0.16 | schema_version 4 |
| rank --project | 0 | 12.075 | `physical_join_order`, hypothesis_count 60, candidate_count 69120, candidate policy top_k_per_pair recorded in the parameter blob |
| project info --decisions | 0 | 0.13 | join_count 60 |
| decide defer | 0 | 0.14 | `ValidationDecision` |
| assemble --project | 1 | 0.14 | `MissingScale`, truthful refusal, no scale in the project |
| export --type audit | 0 | 0.15 | `Export`, written true, schema_version 4 |
| export-verify | 0 | 0.13 | `ExportVerify`, ok true, problems [], file_count 32 |
| project verify | 0 | 0.14 | `ProjectVerify`, ok true, original_count 6 |

The audit export row counts were: source_image 6, fragment 6, fragment_outline_revision 6, edge_arc 288, join_hypothesis 60, rigid_transform 60, algorithm_run 13, provenance_envelope 13, status_event 354, validation_decision 1, coordinate_frame 6. All six source rows carry media_type image/png and color_space RGBAlpha with dimensions matching the files.

Full stdout, stderr, and per-step command logs are outside the repo under `$REPAIR/gate2/logs/` and `$REPAIR/gate/`.

## Limitations

Update, 30 December 2026: the first, second, and fourth items below are addressed by [PILOT-14](../tasks/PILOT-14.md) and recorded with real runs in [pilot-sheet-split.md](pilot-sheet-split.md). This note still records the original run unchanged.

- Canvases above roughly 700 px are too slow for the pure-Python segmenter on this machine. The largest RePAIR 2D group is 6483 by 6483 px.
- 8 of the 22 probed fragments fail `multiple_components` in every configuration. Multi-component single-sheet splitting is Ticket 2.
- The HTR and line commands remain TIFF-only.
- The skip-plus-project `StoreError` described above is unfixed.
- The RePAIR license is not yet recorded in [pilot-public-corpus.md](pilot-public-corpus.md). That recording is a separate decision.
