# Project store

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 has a review window and a workbench window and does not meet its exit criteria. P8 is not started.

`prw project init` creates a project directory. `prw project verify` checks it. A path under a known sync folder draws a warning and is not refused. Passing an export directory or a model-cache path checks that path and does not create it.

## Sub-features

- `project-store-clean` creates a project outside every known sync root and verifies it.
- `project-store-sync` warns for a project, an export directory, and a model cache inside a synthetic `~/Dropbox`, and does not create the extra paths.

## How to get to it (user POV)

- Run `prw project init PATH` and then `prw project verify PATH`.
- The command reads the process home. Point `HOME`, `USERPROFILE`, and `LOCALAPPDATA` at a directory you create under `$SCRATCH`.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID` and `$SCRATCH`.
- Build a synthetic home and unset the variables that name extra roots:

```bash
SYNC_HOME="$SCRATCH/sync-home"
mkdir -p "$SYNC_HOME/Dropbox" "$SYNC_HOME/AppData/Local"
unset PRW_SYNC_ROOTS OneDrive OneDriveConsumer OneDriveCommercial
export HOME="$SYNC_HOME" USERPROFILE="$SYNC_HOME" LOCALAPPDATA="$SYNC_HOME/AppData/Local"
```

- **Create and verify a clean project.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature project-store --entry "prw project init clean" --step init -- project init "$SCRATCH/clean-project"`. Exit code `0`. stderr is one line, `No known sync folder detected. That does not make the folder safe.` `record` is `ProjectInit`. `schema_version` is `2`. `manifest` is `manifest.json`. `records` is `records.sqlite`. `originals` is `originals`. `sync` has one object, `role` `project`, and that object's `message` is the stderr line. `$SCRATCH/clean-project/manifest.json` and `$SCRATCH/clean-project/records.sqlite` exist. `$SCRATCH/clean-project/originals` is an empty directory. Then run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature project-store --entry "prw project verify clean" --step verify -- project verify "$SCRATCH/clean-project"`. Exit code `0`. stderr is the same no-match line. `record` is `ProjectVerify`. `ok` is true. `problems` is an empty array. `original_count` is `0`. `schema_version` is `2`.
- **Warn inside Dropbox and do not create the extra paths.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature project-store --entry "prw project init Dropbox" --step dropbox -- project init "$SYNC_HOME/Dropbox/folio" --export-dir "$SYNC_HOME/Dropbox/export-slot" --model-cache "$SYNC_HOME/Dropbox/model-cache"`. Exit code `0`. stderr is three lines, each `This folder is inside Dropbox. Unpublished images may upload. Choose another folder if that is not intended.` `sync` has three objects, roles `project`, `export`, and `model-cache`, and each `provider` is `Dropbox`. `$SYNC_HOME/Dropbox/folio/manifest.json` exists. `$SYNC_HOME/Dropbox/export-slot` does not exist. `$SYNC_HOME/Dropbox/model-cache` does not exist.
- **Proof.** The evidence directory contains `init`, `verify`, and `dropbox`.

## Gotchas

- The seeded leaf is not an input. The command reads the home of the process that runs it. A home left at the real account makes the result depend on that account.
- `PRW_SYNC_ROOTS`, `OneDrive`, `OneDriveConsumer`, and `OneDriveCommercial` add roots. Unset them before this drive.
- Exit `0` is a warning or a no-match report. The command does not refuse either path.
- `--export-dir` and `--model-cache` do not create those directories and do not write an export or a model cache.
- A Desktop or Documents folder synced by iCloud or OneDrive "Known Folder Move" is not detected reliably on macOS.
