# Fetch model weights

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 has a review window and a workbench window and does not meet its exit criteria. P8 is not started.

`prw model status` reports the pinned PP-OCRv6 medium cache. `prw model fetch` is the one user-initiated HTTPS GET of `medium.safetensors` from zenodo.org, approved by [ADR-0019](../../../../docs/adr/0019-htr-weight-fetch.md). This feature does not run that GET. CI and tests do not run it either. `recognize`, `character-error`, and `language` still do not download weights.

## Sub-features

- `model-fetch-help` shows that `prw --help` lists `model`.
- `model-fetch-status` reports an empty cache and performs no GET.

## How to get to it (user POV)

- `prw model status` reads the cache. `--cache` overrides `PRW_MODEL_CACHE`. Omit both and the cache is the platform user-data directory.
- `prw model fetch --code-version CODE` is the GET. `--cache` is optional. This feature does not run it.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID` and `$SCRATCH`.

- **Confirm the command is listed.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature model-fetch --entry "prw --help" --step help -- --help`. Exit code `0`. stdout lists `model`. The transcript performs no GET.
- **Read an empty cache.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature model-fetch --entry "prw model status" --step status -- model status --cache "$SCRATCH/model-cache"`. Exit code `0`. `record` is `ModelCacheStatus`. `present` is false. `pinned` is false. `label` is `absent`. `filename` is `medium.safetensors`. `expected_sha256` is `sha256:15313b51ace64cbfa81f8f6ef25ad64f04e5a6fb7f7823e67b107527bc081ac9`. `expected_md5` is `e3411a453ce3b9e9efae3f8631d85762`. `license` is `Apache-2.0`. `zenodo_record` is `21788410`. `stated_size` is `63.8 MB`. stderr is `No known sync folder detected. That does not make the folder safe.` `$SCRATCH/model-cache/medium.safetensors` does not exist.
- **Proof.** The evidence directory contains `help` and `status`. No weight file is written under the instance or the checkout.

## Gotchas

- Do not run `prw model fetch` in this feature. That command downloads the Zenodo file.
- `recognize --model` is a local path. A missing path still says the recognizer does not download weights.
- Weights stay out of Git. CI does not fetch them.
