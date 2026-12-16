# Check a sync folder

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 has a review window and a workbench window and does not meet its exit criteria. P8 is not started.

`prw sync-check` warns when a path is under a known cloud-sync folder. It does not refuse the path and it writes nothing. A path under no known root is reported as undetected, and that report does not call the folder safe.

## Sub-features

- `sync-check-dropbox` warns for a path inside a synthetic `~/Dropbox`.
- `sync-check-clean` reports no known root for a path outside every known root.

## How to get to it (user POV)

- Run `prw sync-check PATH`.
- The command reads the process home. Point `HOME`, `USERPROFILE`, and `LOCALAPPDATA` at a directory you create under `$SCRATCH`.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID` and `$SCRATCH`.
- Build a synthetic home and unset the variables that name extra roots:

```bash
SYNC_HOME="$SCRATCH/sync-home"
mkdir -p "$SYNC_HOME/Dropbox/folio-12" "$SCRATCH/clean-folder" "$SYNC_HOME/AppData/Local"
unset PRW_SYNC_ROOTS OneDrive OneDriveConsumer OneDriveCommercial
export HOME="$SYNC_HOME" USERPROFILE="$SYNC_HOME" LOCALAPPDATA="$SYNC_HOME/AppData/Local"
```

- **Warn for a Dropbox path.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature sync-check --entry "prw sync-check Dropbox" --step dropbox -- sync-check "$SYNC_HOME/Dropbox/folio-12"`. Exit code `0`. stderr is empty. `record` is `SyncCheck`. `match.provider` is `Dropbox`. `match.root` is the resolved `$SYNC_HOME/Dropbox`. `message` is `This folder is inside Dropbox. Unpublished images may upload. Choose another folder if that is not intended.` `$SYNC_HOME/Dropbox/folio-12` is still empty.
- **Report a clean path.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature sync-check --entry "prw sync-check clean path" --step clean -- sync-check "$SCRATCH/clean-folder"`. Exit code `0`. stderr is empty. The object has no `match` key. `message` is `No known sync folder detected. That does not make the folder safe.`
- **Proof.** The evidence directory contains `dropbox` and `clean`.

## Gotchas

- The seeded leaf is not an input. The command reads the home of the process that runs it. A home left at the real account makes the result depend on that account.
- `PRW_SYNC_ROOTS`, `OneDrive`, `OneDriveConsumer`, and `OneDriveCommercial` add roots. Unset them before this drive.
- Exit `0` is a warning or a no-match report. The command does not refuse either path.
- A Desktop or Documents folder synced by iCloud or OneDrive "Known Folder Move" is not detected reliably on macOS.
