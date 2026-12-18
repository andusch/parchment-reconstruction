# Recognize supplied lines

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 has a review window and a workbench window and does not meet its exit criteria. P8 is not started.

`recognize-lines` crops each supplied line from a source image and recognizes the crop with a local `medium.safetensors`. The checks below refuse a missing weight path. They do not download weights, they do not detect lines, and they do not print a reading.

## Sub-features

- `recognize-lines-help` shows that `prw --help` lists `recognize-lines`.
- `recognize-lines-missing-weight` rejects a model path that is not a local `medium.safetensors` file.

## How to get to it (user POV)

- Run `prw recognize-lines IMAGE --model PATH --geometry FILE --derivative-dir DIR --label LABEL --code-version CODE --foreground-threshold N --pixels-per-mm N --uncertainty N --operator-id ACTOR --session-id SESSION`.
- The geometry file lists baselines and regions in source pixels. The command does not draw lines and does not detect them.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID`, `$CODE`, and `$SCRATCH`.

- **Confirm the command is listed.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature recognize-lines --entry "prw --help" --step help -- --help`. Exit code `0`. stdout lists `recognize-lines`. The transcript performs no GET.
- **Reject a missing weight.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature recognize-lines --entry "prw recognize-lines missing weight" --step missing-weight -- recognize-lines "$SCRATCH/fragment.tif" --model "$SCRATCH/no-such/medium.safetensors" --geometry "$SCRATCH/lines.json" --derivative-dir "$SCRATCH/derivatives" --label shelf-4 --code-version "$CODE" --foreground-threshold 1 --pixels-per-mm 10 --uncertainty 0.1 --operator-id local-operator --session-id session-1`. Exit code `2`. stdout is empty. stderr contains `does not download weights`. stderr contains `medium.safetensors`.
- **Proof.** The evidence directory contains `help` and `missing-weight`. Neither transcript downloads a weight file or writes a derivative.

## Gotchas

- The weight file stays outside Git and outside this instance. Do not fetch `medium.safetensors` to make the command succeed.
- A successful recognition needs both the `htr` group and a local `medium.safetensors`. This feature does not drive that success.
- The command does not find lines on a page. The geometry file supplies them.
- There is no claimed-ppi flag. `pixels_per_mm` is a measured scale.
- `$CODE` is the doctor export. A dirty worktree does not change that SHA.
