# Report language-score quality

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 is Done. P8 is not started.

Report language-score quality writes a frozen synthetic reading pair under scratch, then a language-score quality report beside that fixture's labels. The first report states that no previous language-score quality report exists. The seeded leaf's `labels.json` stays unchanged. The command writes no character error rate.

## Sub-features

- `language-quality-fixture` writes the frozen pair, `language_request.json`, and `kind: language_reading_pair` rows.
- `language-quality-report` writes `language_score_quality` for that fixture.
- `language-quality-once` refuses a second write of the same fixture.

## How to get to it (user POV)

- Run `prw language-quality --generate-fixture` with a benchmarks directory.
- Run `prw language-quality` again without `--generate-fixture` to score that fixture.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID`, `$CODE`, `$SCRATCH`, and `$BENCHMARKS`.
- The language-quality fixture uses `$SCRATCH/language-quality/benchmarks`. It does not use the seeded `$BENCHMARKS`.

- **Record the seeded label file.** Run `shasum -a 256 "$BENCHMARKS/labels.json"` and keep the digest.
- **Write the fixture.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature language-quality --entry "prw language-quality --generate-fixture" --step fixture -- language-quality --generate-fixture --benchmarks "$SCRATCH/language-quality/benchmarks" --code-version "$CODE"`. Exit code `0`. `provenance.algorithm_name` is `synthetic_language_quality`. The provenance object has no `random_seed` key. `$SCRATCH/language-quality/benchmarks/labels.json` exists. `$SCRATCH/language-quality/benchmarks/language_request.json` exists. `$SCRATCH/language-quality/benchmarks/manifest.json` does not exist. No `.tif` file is written.
- **Record the language-quality label file.** Run `shasum -a 256 "$SCRATCH/language-quality/benchmarks/labels.json"` and keep the digest.
- **Write the report.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature language-quality --entry "prw language-quality synthetic pair" --step report -- language-quality --benchmarks "$SCRATCH/language-quality/benchmarks" --code-version "$CODE"`. Exit code `0`. `metric` is `language_score_quality`. `algorithm_name` is `admitted_reading_language`. `algorithm_version` is `1`. `model_hash` is `absent`. `random_seed` is `absent`. `claim` is `synthetic-fixture result`. `evaluation_item_count` is `1`. `success_count` is `1`. `language_score_quality` is `1`. `previous_report` is `absent`. `previous_report_statement` is `No previous language-score quality report exists.`. `limiting_questions` is `Q-SCI-15`. Stdout does not contain `character_error_rate`, `edit_distance`, `perplexity`, or `correct_join`. The file `$SCRATCH/language-quality/benchmarks/language_quality/language-quality-0001.json` exists.
- **Label files are unchanged.** The language-quality fixture `shasum` matches the reading taken after the fixture step. The seeded `$BENCHMARKS/labels.json` digest matches the first reading.
- **Refuse a second fixture.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature language-quality --entry "prw language-quality --generate-fixture again" --step once -- language-quality --generate-fixture --benchmarks "$SCRATCH/language-quality/benchmarks" --code-version "$CODE"`. Exit code `2`. stdout is empty. stderr contains `written once`.
- **Proof.** The evidence directory contains `fixture`, `report`, and `once`.

## Gotchas

- The report scores a frozen `kind: language_reading_pair` row. The language scorer does not read `labels.json`. Do not open `labels.json` to decide whether the fraction is high enough. There is no pass threshold.
- `claim` is `synthetic-fixture result`. The report does not measure accuracy on a real manuscript. It does not write character error rate.
- The fixture directory is under `$SCRATCH`. Scoring the seeded leaf's `labels.json` is a different store and is not this feature.
- Rank joins, Reject hypothesis, Keep as hypothesis, and Defer are unchanged. This command adds no dock.
