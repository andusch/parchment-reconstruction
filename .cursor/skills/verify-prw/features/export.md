# Export a metadata-only or audit bundle

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is not started.

`prw export` writes a directory bundle from an existing project. The default type is metadata-only and labeled non-auditable. `--type audit` copies master bytes from `originals/` into `sources/`, named by the lowercase SHA-256 hex digest. `--dry-run` lists every file, byte count, and hash and writes nothing. Actor strings are omitted unless `--include-actor-strings` is set. Every join is a hypothesis. Rank 1 is not a mate.

## Sub-features

- `export-dry-run` lists the bundle and writes nothing.
- `export-write` writes the same files the dry run listed.
- `export-audit` writes an audit bundle with master bytes and hashes.

## How to get to it (user POV)

- Run `prw project init PATH`, `prw rank --project PATH`, then `prw export --project PATH --out DIR`.
- Pass `--dry-run` to list without writing.
- Pass `--type audit` to copy master bytes into `sources/`.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID`, `$CODE`, `$SCRATCH`, `$FRAGMENT_A_PATH`, and `$FRAGMENT_B_PATH`.
- Build a synthetic home and unset the variables that name extra roots:

```bash
SYNC_HOME="$SCRATCH/export-home"
mkdir -p "$SYNC_HOME/AppData/Local"
unset PRW_SYNC_ROOTS OneDrive OneDriveConsumer OneDriveCommercial
export HOME="$SYNC_HOME" USERPROFILE="$SYNC_HOME" LOCALAPPDATA="$SYNC_HOME/AppData/Local"
```

- **Create the project and store a rank.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export --entry "prw project init" --step init -- project init "$SCRATCH/export-project"`. Exit code `0`. Then run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export --entry "prw rank --project" --step stored -- rank --project "$SCRATCH/export-project" --image piece-a "$FRAGMENT_A_PATH" --image piece-b "$FRAGMENT_B_PATH" --foreground-threshold 1 --code-version "$CODE" --pixels-per-mm 10 --uncertainty 0.1`. Exit code `0`.
- **Dry-run lists and writes nothing.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export --entry "prw export --dry-run" --step dry -- export --project "$SCRATCH/export-project" --out "$SCRATCH/export-bundle" --dry-run`. Exit code `0`. `record` is `Export`. `dry_run` is true. `written` is false. `label` is `non-auditable`. `actor_strings` is `omitted`. `banner` is `Every join is a hypothesis. Rank 1 is not a mate.` `$SCRATCH/export-bundle` does not exist.
- **Write the bundle.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export --entry "prw export" --step write -- export --project "$SCRATCH/export-project" --out "$SCRATCH/export-bundle"`. Exit code `0`. `written` is true. `$SCRATCH/export-bundle/bundle_manifest.json` and `$SCRATCH/export-bundle/README` exist. `$SCRATCH/export-bundle/sources` does not exist. `$SCRATCH/export-bundle/records/gap_region.jsonl` is empty.
- **Write an audit bundle.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature export --entry "prw export --type audit" --step audit -- export --project "$SCRATCH/export-project" --out "$SCRATCH/export-audit" --type audit`. Exit code `0`. `export_type` is `audit`. `$SCRATCH/export-audit/sources/` exists. Each file name is a lowercase SHA-256 hex digest and matches a file in `$SCRATCH/export-project/originals/`.
- **Proof.** The evidence directory contains `init`, `stored`, `dry`, `write`, and `audit`.

## Gotchas

- `--out` is required. The command does not write into the project's `exports/` unless that path is named.
- A non-empty destination is refused. A sync-folder warning does not refuse.
- Metadata-only writes no `sources/`. Audit copies master bytes and does not fall back to metadata-only when a cited original is missing or fails its checksum.
