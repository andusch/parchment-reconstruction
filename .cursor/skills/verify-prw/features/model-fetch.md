# Fetch model weights

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 has a review window and a workbench window and does not meet its exit criteria. P8 is not started.

This checkout has no model-fetch command. [ADR-0019](../../../../docs/adr/0019-htr-weight-fetch.md) records the only approved network call: one user-initiated HTTPS GET of the pinned `medium.safetensors` from zenodo.org. This feature does not perform that GET. CI and tests do not perform it either. `recognize`, `character-error`, and `language` still do not download weights. The SHA-256 pin is not in the repository.

## Sub-features

- `model-fetch-absent` shows that `prw --help` does not offer a `model` command.
- `model-fetch-not-run` records that this feature performs no GET.

## How to get to it (user POV)

- There is no `prw model` command in this checkout. Do not fetch `medium.safetensors`.
- When a later command exists, the person at the machine starts the GET. Nothing starts it for them.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID`.

- **Confirm the command is absent.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature model-fetch --entry "prw --help" --step help -- --help`. Exit code `0`. stdout lists the existing commands and does not list a `model` command. The transcript performs no GET.
- **Proof.** The evidence directory contains `help`. No weight file is written under the instance or the checkout.

## Gotchas

- Do not download the Zenodo file to make a later recognition succeed.
- The SHA-256 pin is not in the repository. Do not add it while driving this feature.
- `recognize --model` is a local path. A missing path still says the recognizer does not download weights.
- Weights stay out of Git. CI does not fetch them.
