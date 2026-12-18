# Detect text lines

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 has a review window and a workbench window and does not meet its exit criteria. P8 is not started.

Detect text lines writes a synthetic page and one fragment under scratch, then a region intersection-over-union report beside that fixture's labels. The first report states that no previous line-detection report exists. The seeded leaf's `labels.json` stays unchanged. The command does not download a segmenter and does not call HTR.

## Sub-features

- `detect-lines-fixture` writes the page TIFF, the fragment TIFF, and `kind: line_geometry` rows.
- `detect-lines-report` writes `region_intersection_over_union` for that fragment when Kraken 7.1.1 is installed.
- `detect-lines-once` refuses a second write of the same fixture.

## How to get to it (user POV)

- Run `prw detect-lines --generate-fixture` with a benchmarks directory and an images directory.
- Run `prw detect-lines` again without `--generate-fixture` to score that fragment.
- The `htr` group must already be installed for the score. This feature does not install it and does not fetch a model.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID`, `$CODE`, `$SCRATCH`, and `$BENCHMARKS`.
- The line fixture uses `$SCRATCH/line-geometry/benchmarks` and `$SCRATCH/line-geometry/images`. It does not use the seeded `$BENCHMARKS`.
- Kraken 7.1.1 from the `htr` group is installed. The score step calls the bundled segmenter.

- **Record the seeded label file.** Run `shasum -a 256 "$BENCHMARKS/labels.json"` and keep the digest.
- **Write the fixture.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature detect-lines --entry "prw detect-lines --generate-fixture" --step fixture -- detect-lines --generate-fixture --benchmarks "$SCRATCH/line-geometry/benchmarks" --images "$SCRATCH/line-geometry/images" --code-version "$CODE"`. Exit code `0`. `provenance.algorithm_name` is `synthetic_line_geometry`. The provenance object has no `random_seed` key. `$SCRATCH/line-geometry/benchmarks/labels.json` exists. `$SCRATCH/line-geometry/benchmarks/manifest.json` does not exist. `$SCRATCH/line-geometry/images/page.tif` exists. `$SCRATCH/line-geometry/images/fragment.tif` exists.
- **Record the line label file.** Run `shasum -a 256 "$SCRATCH/line-geometry/benchmarks/labels.json"` and keep the digest.
- **Write the report.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature detect-lines --entry "prw detect-lines synthetic fragment" --step report -- detect-lines --benchmarks "$SCRATCH/line-geometry/benchmarks" --images "$SCRATCH/line-geometry/images" --code-version "$CODE"`. Exit code `0`. `metric` is `region_intersection_over_union`. `algorithm_name` is `bundled_kraken_segmenter`. `algorithm_version` is `1`. `frame` is `fragment_local_mm`. `claim` is `synthetic-fixture result`. `pass_threshold` is `absent`. `htr_called` is false. `random_seed` is `absent`. `model_hash` starts with `sha256:`. `limiting_questions` is `Q-SCI-15`. `previous_report` is `absent`. `previous_report_statement` is `No previous line-detection report exists.`. `reference_regions` has three entries. Stdout does not contain `correct_join`. The file `$SCRATCH/line-geometry/benchmarks/line_detection/line-detection-0001.json` exists.
- **Label files are unchanged.** The line-fixture `shasum` matches the reading taken after the fixture step. The seeded `$BENCHMARKS/labels.json` digest matches the first reading.
- **Refuse a second fixture.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature detect-lines --entry "prw detect-lines --generate-fixture again" --step once -- detect-lines --generate-fixture --benchmarks "$SCRATCH/line-geometry/benchmarks" --images "$SCRATCH/line-geometry/images" --code-version "$CODE"`. Exit code `2`. stdout is empty. stderr contains `written once`.
- **Proof.** The evidence directory contains `fixture`, `report`, and `once`.

## Gotchas

- The report scores frozen `kind: line_geometry` regions. It does not read those rows during detection. Do not open `labels.json` to decide whether an intersection-over-union is high enough. There is no pass threshold.
- `claim` is `synthetic-fixture result`. The report does not measure accuracy on a real manuscript.
- The segmenter is `blla.mlmodel` inside the installed Kraken wheel. The command does not download it and does not fetch another segmentation model.
- The fixture directory is under `$SCRATCH`. Scoring the seeded leaf's `labels.json` is a different store and is not this feature.
- Rank joins, Reject hypothesis, Keep as hypothesis, and Defer are unchanged. This command adds no dock.
