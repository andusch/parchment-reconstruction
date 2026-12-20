# Verify a written bundle

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is not started.

`prw export-verify BUNDLE` recomputes every hash recorded in `bundle_manifest.json`. The manifest does not hash itself. A mismatch names the file. Every join is a hypothesis. Rank 1 is not a mate.

## Sub-features

- `export-verify-metadata` matches a written metadata-only bundle.
- `export-verify-audit` matches a written audit bundle, including `sources/` hashes.
- `export-verify-mismatch` names a tampered file and exits non-zero.

## How to get to it (user POV)

- Run `prw export --project PATH --out DIR`, then `prw export-verify DIR`.
- Run `prw export --project PATH --out DIR --type audit`, then `prw export-verify DIR`.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID`, `$CODE`, `$SCRATCH`, `$FRAGMENT_A_PATH`, and `$FRAGMENT_B_PATH`.
- Build a synthetic home and unset the variables that name extra roots:

```bash
SYNC_HOME="$SCRATCH/export-verify-home"
mkdir -p "$SYNC_HOME/AppData/Local"
unset PRW_SYNC_ROOTS OneDrive OneDriveConsumer OneDriveCommercial
export HOME="$SYNC_HOME" USERPROFILE="$SYNC_HOME" LOCALAPPDATA="$SYNC_HOME/AppData/Local"
```

- **Create the project and store a rank.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export-verify --entry "prw project init" --step init -- project init "$SCRATCH/export-verify-project"`. Exit code `0`. Then run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export-verify --entry "prw rank --project" --step stored -- rank --project "$SCRATCH/export-verify-project" --image piece-a "$FRAGMENT_A_PATH" --image piece-b "$FRAGMENT_B_PATH" --foreground-threshold 1 --code-version "$CODE" --pixels-per-mm 10 --uncertainty 0.1`. Exit code `0`.
- **Write a metadata-only bundle.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export-verify --entry "prw export" --step write -- export --project "$SCRATCH/export-verify-project" --out "$SCRATCH/export-verify-bundle"`. Exit code `0`. `written` is true. `$SCRATCH/export-verify-bundle/sources` does not exist.
- **Verify the metadata-only bundle.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export-verify --entry "prw export-verify" --step metadata -- export-verify "$SCRATCH/export-verify-bundle"`. Exit code `0`. `record` is `ExportVerify`. `ok` is true. `label` is `non-auditable`. `problems` is empty. `banner` is `Every join is a hypothesis. Rank 1 is not a mate.` No listed path is `bundle_manifest.json`.
- **Write an audit bundle.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export-verify --entry "prw export --type audit" --step audit-write -- export --project "$SCRATCH/export-verify-project" --out "$SCRATCH/export-verify-audit" --type audit`. Exit code `0`. `$SCRATCH/export-verify-audit/sources/` exists.
- **Verify the audit bundle.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export-verify --entry "prw export-verify audit" --step audit -- export-verify "$SCRATCH/export-verify-audit"`. Exit code `0`. `ok` is true. `export_type` is `audit`. Each `sources/` file hash matches `sha256:` plus the file name.
- **Tamper one listed file.** Append a newline to `$SCRATCH/export-verify-bundle/README`. Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export-verify --entry "prw export-verify mismatch" --step mismatch -- export-verify "$SCRATCH/export-verify-bundle"`. Exit code `1`. `ok` is false. `problems` contains `Hash mismatch: README`. stderr names `README`.
- **Proof.** The evidence directory contains `init`, `stored`, `write`, `metadata`, `audit-write`, `audit`, and `mismatch`.

## Gotchas

- The command takes the bundle directory. It does not open the project.
- Metadata-only source hashes stay recorded and are not recomputed from omitted bytes.
- A missing bundle exits `2`. A hash mismatch exits `1` and names the file.
