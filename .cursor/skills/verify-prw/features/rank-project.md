# Store a rank

- Status: Active
- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is not started.

`prw rank --project` writes the rank and its validation decisions into an existing project. A schema version 1 or 2 project is migrated to schema version 3 when opened. Stdout stays the physical join order. A sync-folder warning does not refuse the path. Each cited source is read, checked against the recorded hash, and stored under `originals/` by content hash. Without `--project`, the rank stays in memory.

## Sub-features

- `rank-project-same-ids` prints the same join ids with and without `--project`.
- `rank-project-decisions` stores `1=reject` and `2=accept` and a second process reads them back.
- `rank-project-verify` checks the project after that write.

## How to get to it (user POV)

- Run `prw project init PATH`, then `prw rank --project PATH` with the same image flags as a rank that has no project.
- Pass `--decision 1=reject` and `--decision 2=accept` with `--project`.
- Run `prw project verify PATH`, then `prw project info PATH --decisions`.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID`, `$CODE`, `$SCRATCH`, `$FRAGMENT_A_PATH`, and `$FRAGMENT_B_PATH`.
- Build a synthetic home and unset the variables that name extra roots:

```bash
SYNC_HOME="$SCRATCH/rank-home"
mkdir -p "$SYNC_HOME/AppData/Local"
unset PRW_SYNC_ROOTS OneDrive OneDriveConsumer OneDriveCommercial
export HOME="$SYNC_HOME" USERPROFILE="$SYNC_HOME" LOCALAPPDATA="$SYNC_HOME/AppData/Local"
```

- **Create the project.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature rank-project --entry "prw project init" --step init -- project init "$SCRATCH/rank-project"`. Exit code `0`. stderr is `No known sync folder detected. That does not make the folder safe.` `record` is `ProjectInit`. `schema_version` is `3`.
- **Rank without a project.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature rank-project --entry "prw rank" --step plain -- rank --image piece-a "$FRAGMENT_A_PATH" --image piece-b "$FRAGMENT_B_PATH" --foreground-threshold 1 --code-version "$CODE" --pixels-per-mm 10 --uncertainty 0.1`. Exit code `0`. `record` is `physical_join_order`. `hypothesis_count` is `32`. `joins` has 10 objects. Every `epistemic_class` is `hypothesis`. Every `channel` is `physical`.
- **Rank into the project and record two decisions.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature rank-project --entry "prw rank --project" --step stored -- rank --project "$SCRATCH/rank-project" --decision 1=reject --decision 2=accept --image piece-a "$FRAGMENT_A_PATH" --image piece-b "$FRAGMENT_B_PATH" --foreground-threshold 1 --code-version "$CODE" --pixels-per-mm 10 --uncertainty 0.1`. Exit code `0`. stdout equals the `plain` step stdout, including every join `id`. stderr is the same no-match line. The JSON does not contain `decision`.
- **Verify the project.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature rank-project --entry "prw project verify" --step verify -- project verify "$SCRATCH/rank-project"`. Exit code `0`. `record` is `ProjectVerify`. `ok` is true. `problems` is an empty array. `schema_version` is `3`. `original_count` is `2`.
- **Read the decisions back.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature rank-project --entry "prw project info --decisions" --step decisions -- project info "$SCRATCH/rank-project" --decisions`. Exit code `0`. `record` is `ProjectInfo`. `join_ids` has 32 strings and includes every join `id` from the `plain` step. `decisions` has 2 objects. The first `decision` is `reject` and its `target_hypothesis_id` is the first join `id` from the `plain` step. The second `decision` is `accept` and its `target_hypothesis_id` is the second join `id`. Both `actor` values are `local-operator`.
- **Proof.** The evidence directory contains `init`, `plain`, `stored`, `verify`, and `decisions`.

## Gotchas

- `--project` opens a project. It does not create one. `project init` comes first.
- `--decision` without `--project` exits `2`. Stdout is empty.
- Rank 1 is a position in the full physical order. It is a hypothesis. The printed JSON does not gain a decision field.
- Rank persist copies each cited source into `originals/` after the checksum matches the recorded hash. `original_count` is `2` for this two-fragment pool. A checksum mismatch exits `2`.
- The home of the process selects the sync-folder check. A home left at the real account makes the warning depend on that account.
