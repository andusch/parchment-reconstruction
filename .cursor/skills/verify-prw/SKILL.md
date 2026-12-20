---
name: verify-prw
description: Drive the parchment-workbench headless CLI (prw), the review window (prw-review), and the workbench window (prw-workbench) from a disposable synthetic-fixture directory and capture command transcripts. Use when verifying any prw command (agree, assemble, assembly-rank, character-error, decide, declared-sum, detect-lines, edge, export, export-verify, frame, generate, join-presence, language, language-quality, model, placement-error, project, provenance, rank, readings, recall, recognize, recognize-lines, segment, sync-check, verify), the flags --claimed-ppi, --enclosed-background-treatment, and --border-mount-treatment, provenance output, the offscreen review window and workbench window (with a measured scale or in source pixels when the scale pair is omitted), or when a change to those commands needs a user-level proof.
---

# Verify parchment-workbench

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is not started.

The surfaces this skill drives are the headless CLI, the review window, and the workbench window. `prw` and `python -m prw.cli` both call `prw.cli:main`. `prw-review` and `python -m prw.review_window` both call `prw.review_window:main`. That window blocks in the Qt event loop and prints nothing. The review-window feature launches the same entry on `QT_QPA_PLATFORM=offscreen` through `drive_review.py`, which calls `main`, reads the widgets, and exits. `prw-workbench` and `python -m prw.workbench_window` both call `prw.workbench_window:main`. The workbench-window feature launches that entry the same way through `drive_workbench.py`. There is no URL and no port. Do not report a library call or a pytest as this proof.

Command names are unfrozen. Drive the commands below as they are. Every name on the doctor `commands` line has a feature file. `prw-review` is the review-window feature and `prw-workbench` is the workbench-window feature. `--claimed-ppi` and `--enclosed-background-treatment` are on the USAGE paths in the segment, rank, recall, and assembly feature files. `--border-mount-treatment` is on the segment and rank feature files. A run that skips a feature file has not verified that command.

Run every helper command below from the checkout root, so `uv run` selects this project.

## Launch

```text
uv run python .cursor/skills/verify-prw/verify_prw.py launch
```

Launch creates `$TMPDIR/prw-verify/<run-id>/` outside the checkout, with empty `images/`, `benchmarks/`, and `scratch/` directories. It then runs the seed and one checksum self-check. Ready means both exited 0, the page file matches the image manifest, and doctor passes. The self-check transcripts live in that instance's `seed/` directory and are deleted on cleanup. They are not proof. Drive `verify` again through `run` before claiming the checksum path.

The seed command, with `CODE` equal to `git rev-parse HEAD` at launch, is:

```text
uv run python -m prw.cli generate \
  --benchmarks <instance>/benchmarks \
  --images <instance>/images \
  --missing-fragment-percentage 0 \
  --edge-erosion 0 \
  --rotation 0 \
  --lighting-variation 0 \
  --random-seed 3 \
  --code-version CODE
```

Ready prints `prw-verify ready <run-id>` and the doctor fields. A failed launch removes the instance it created and prints `prw-verify launch failed; instance removed <run-id>`. There is no migration and no server. The seed does not write `manifest.json` or `originals/`.

Two run ids can launch at the same time. They do not share directories. This CLI has no shared desktop session.

`code_version` is that commit SHA. A dirty worktree can still be ready: doctor prints `worktree: dirty` and does not fail for that. The SHA does not include uncommitted edits. Doctor fails when HEAD changes after launch.

## Doctor

```text
uv run python .cursor/skills/verify-prw/verify_prw.py doctor --run RUN_ID
```

Run doctor before driving whenever a command fails or the tree changes. Success prints `prw-verify doctor ok` and these lines:

- `run_id`, `root`, `images`, `benchmarks`, `scratch`
- `page`, `page_hash`, `page_bytes`
- `fragments` (space-separated manifest fragment file names, at least two)
- `version` (`0.0.0`)
- `code_version` (HEAD at launch, still the current HEAD)
- `worktree` (`clean` or `dirty`)
- `commands` (`agree,assemble,assembly-rank,character-error,decide,declared-sum,detect-lines,edge,export,export-verify,frame,generate,join-presence,language,language-quality,model,placement-error,project,provenance,rank,readings,recall,recognize,recognize-lines,segment,sync-check,verify`)

Doctor is the readiness check. It re-hashes the seeded page and fragment files, re-reads `image_manifest.json`, requires `benchmarks/labels.json` and `benchmarks/provenance.json`, confirms `prw --help` and `prw.__version__`, and refuses a stale or live `active.pid`. It does not write the instance, the evidence directory, or source files. A failure prints the reason on stderr and does not print `prw-verify doctor ok`.

Export the same check as shell assignments:

```text
eval "$(uv run python .cursor/skills/verify-prw/verify_prw.py exports --run RUN_ID)"
```

That sets `RUN_ID`, `ROOT`, `IMAGES`, `BENCHMARKS`, `SCRATCH`, `PAGE`, `PAGE_HASH`, `PAGE_BYTES`, `CODE`, `FRAGMENT_A`, `FRAGMENT_B`, `FRAGMENT_A_PATH`, `FRAGMENT_B_PATH`, `FRAGMENT_A_HASH`, and `FRAGMENT_B_HASH`.

## Drive

Each drive is a new session. Its standard input is that session's controlling terminal. Standard output and standard error are separate pipes. From the checkout root the harness runs `uv run python -m prw.cli`, `uv run python -m prw.review_window`, `uv run python .cursor/skills/verify-prw/drive_review.py`, `uv run python -m prw.workbench_window`, or `uv run python .cursor/skills/verify-prw/drive_workbench.py`, according to `--program`.

`run` refuses when doctor would fail, when this run id already has a drive in progress, and when an argument points at `data/`, `scans/`, `real_data/`, or a TIFF inside the checkout. One run id is one instance. A second concurrent `run` on that id exits 1 with `This run already has a drive in progress.` Start another `launch` when you need a second instance.

`--program` chooses the process. `prw` is the default and runs `python -m prw.cli`. `prw-review` runs `python -m prw.review_window` with `QT_QPA_PLATFORM=offscreen`. `prw-review-offscreen` runs `.cursor/skills/verify-prw/drive_review.py` on that same platform. `prw-workbench` runs `python -m prw.workbench_window` with `QT_QPA_PLATFORM=offscreen`. `prw-workbench-offscreen` runs `.cursor/skills/verify-prw/drive_workbench.py` on that same platform. The review-window and workbench-window features are the only ones that pass `--program`.

```text
uv run python .cursor/skills/verify-prw/verify_prw.py run \
  --run "$RUN_ID" \
  --feature FEATURE \
  --entry "ENTRY" \
  --step STEP \
  -- <prw arguments>
```

`FEATURE` and `STEP` are lowercase words separated by hyphens. `ENTRY` is the user entry point from the feature file, on one line. The helper exits with the CLI status. Exit 1 or 2 from the CLI is the observation when the feature says so, and the evidence files are still written. A harness refusal exits 2 and does not leave a finished evidence directory.

Follow `.cursor/skills/verify-prw/features/README.md` and the feature file. Parse JSON stdout. Assert fields. Do not treat a skipped entry point as verified through another command.

## Evidence

Finished transcripts are written to:

```text
.cursor/skills/verify-prw/artifacts/<feature>/<run-id>/<step>/
```

| File | Contents |
| --- | --- |
| `command.txt` | The exact argv the harness executed |
| `stdout.txt` | Standard output |
| `stderr.txt` | Standard error |
| `exit_code.txt` | The CLI status |
| `cwd.txt` | The checkout root |
| `meta.txt` | `feature`, `entry`, `step`, and `run_id` |

A proof captures the command and the resulting state. For a file the command must leave unchanged, record a second observation (a later `verify`, a matching manifest hash, or `shasum -a 256` before and after). The seeded leaf is the baseline. A journey that needs a different fixture writes it under `$SCRATCH` and says so. Do not point a journey at `labels.json` to decide whether a join is correct.

## Cleanup

```text
uv run python .cursor/skills/verify-prw/verify_prw.py cleanup --run RUN_ID
```

Cleanup signals only the process recorded for that run, and only when `ps` shows `prw.cli`, `prw.review_window`, `drive_review.py`, `prw.workbench_window`, or `drive_workbench.py` and the process group is that session. It then deletes `$TMPDIR/prw-verify/<run-id>/`. It does not delete `.cursor/skills/verify-prw/artifacts/`. A second cleanup prints `prw-verify cleanup absent <run-id>` and exits 0. Run cleanup after a failed drive so the temp directory does not stay behind. Keep the evidence.

## Helpers

The helper is `.cursor/skills/verify-prw/verify_prw.py`. It uses the Python standard library and is not a runtime dependency of `parchment-workbench`. Invoke it with `uv run python`.

```text
uv run python .cursor/skills/verify-prw/verify_prw.py launch
uv run python .cursor/skills/verify-prw/verify_prw.py doctor --run RUN_ID
uv run python .cursor/skills/verify-prw/verify_prw.py exports --run RUN_ID
uv run python .cursor/skills/verify-prw/verify_prw.py run --run RUN_ID --feature FEATURE --entry "ENTRY" --step STEP -- <prw arguments>
uv run python .cursor/skills/verify-prw/verify_prw.py run --run RUN_ID --feature FEATURE --entry "ENTRY" --step STEP --program prw-review -- --help
uv run python .cursor/skills/verify-prw/verify_prw.py run --run RUN_ID --feature FEATURE --entry "ENTRY" --step STEP --program prw-review-offscreen -- <prw-review arguments>
uv run python .cursor/skills/verify-prw/verify_prw.py run --run RUN_ID --feature FEATURE --entry "ENTRY" --step STEP --program prw-workbench -- --help
uv run python .cursor/skills/verify-prw/verify_prw.py run --run RUN_ID --feature FEATURE --entry "ENTRY" --step STEP --program prw-workbench-offscreen -- <prw-workbench arguments>
uv run python .cursor/skills/verify-prw/verify_prw.py cleanup --run RUN_ID
```

When the commands or the feature map change, run `/maintain-verification-skill`.
