# Print the declared weighted sum

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 is Done. P8 is not started.

Print the declared weighted sum writes a fused sort of joins that have both a physical score and a language score. A join with only a physical score stays out of that list. The comparison writes one report on the frozen language-quality pair and cites the ragged tear freeze. Rank joins stays on the physical channel.

## Sub-features

- `declared-sum-sort` prints the fused order for a JSON request.
- `declared-sum-physical-only` leaves a physical-only join out of the fused list.
- `declared-sum-comparison` writes the first frozen-fixture comparison.

## How to get to it (user POV)

- Run `prw declared-sum --input` with a JSON request, `--code-version`, and `--recorded-at`.
- Run `prw declared-sum --benchmarks` with `--ragged-benchmarks` after the language-quality fixture and a ragged leaf exist.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID`, `$CODE`, and `$SCRATCH`.
- The fused-sort request and the comparison fixtures live under `$SCRATCH`. They do not use the seeded `$BENCHMARKS`.

- **Write the fused-sort request.** Write `$SCRATCH/declared-sum/fused.json` with source hash `sha256:4398e645c2b2c267bd45ffb7b311675733cad13046538fc0ee9e767ace05b51f`, run id `00000000-0000-4000-8000-000000000002`, hypothesis type `join`, known-reading join `00000000-0000-4000-8000-000000000011` with physical score `0.0` and language score `5`, alternative join `00000000-0000-4000-8000-000000000012` with physical score `0.0` and language score `4`, and join `00000000-0000-4000-8000-000000000013` with physical score `-0.4` and no language score.
- **Print the fused sort.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature declared-sum --entry "prw declared-sum fused pair" --step sort -- declared-sum --input "$SCRATCH/declared-sum/fused.json" --code-version "$CODE" --recorded-at 2020-01-01T00:00:00Z`. Exit code `0`. `record` is `declared_weighted_sum`. `l_max` is `5`. `joins` has two rows. The first `hypothesis_id` is `00000000-0000-4000-8000-000000000011`. `envelope.algorithm_name` is `declared_weighted_sum`. `envelope.algorithm_version` is `1`. The envelope has no `random_seed` key. The parameter blob records `weight_physical` `1.0` and `weight_language` `0.25`. The blob has no `htr` key. Join `00000000-0000-4000-8000-000000000013` is absent from `joins`.
- **Write the language-quality fixture.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature declared-sum --entry "prw language-quality --generate-fixture" --step quality-fixture -- language-quality --generate-fixture --benchmarks "$SCRATCH/declared-sum/quality" --code-version "$CODE"`. Exit code `0`.
- **Write the ragged leaf.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature declared-sum --entry "prw generate ragged leaf" --step ragged -- generate --benchmarks "$SCRATCH/declared-sum/ragged/benchmarks" --images "$SCRATCH/declared-sum/ragged/images" --missing-fragment-percentage 0 --edge-erosion 0.15 --rotation 0.3 --lighting-variation 0.25 --random-seed 3 --code-version "$CODE"`. Exit code `0`.
- **Record both label files.** Run `shasum -a 256 "$SCRATCH/declared-sum/quality/labels.json"` and `shasum -a 256 "$SCRATCH/declared-sum/ragged/benchmarks/labels.json"` and keep the digests.
- **Write the comparison.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature declared-sum --entry "prw declared-sum comparison" --step comparison -- declared-sum --benchmarks "$SCRATCH/declared-sum/quality" --ragged-benchmarks "$SCRATCH/declared-sum/ragged/benchmarks" --code-version "$CODE"`. Exit code `0`. `metric` is `declared_weighted_sum_order`. `algorithm_name` is `declared_weighted_sum`. `algorithm_version` is `1`. `weight_physical` is `1.0`. `weight_language` is `0.25`. `l_max` is `5`. `rank_joins_channel` is `physical`. `claim` is `synthetic-fixture result`. `previous_report` is `absent`. The file `$SCRATCH/declared-sum/quality/declared_sum/declared-sum-0001.json` exists.
- **Label files are unchanged.** Both `shasum` readings match the values taken after the fixture steps.
- **Proof.** The evidence directory contains `sort`, `quality-fixture`, `ragged`, and `comparison`.

## Gotchas

- The fused sort does not read `labels.json`. Do not open that file to decide the fused order.
- Rank joins, Reject hypothesis, Keep as hypothesis, and Defer stay unchanged. This command adds no dock.
- `prw rank` still prints `physical_join_order`. This command does not change that default.
