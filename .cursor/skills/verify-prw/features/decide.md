# Record a validation decision

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 has a review window and a workbench window and does not meet its exit criteria. P8 is not started.

`prw decide` appends accept, reject, or defer on one hypothesis already stored in a project. A schema version 1 project is migrated to schema version 2 when opened. The actor is `local-operator`. The hypothesis row stays as it was. Every join is a hypothesis. Rank 1 is not a mate.

## Sub-features

- `decide-reject-join` rejects the first join from a stored rank and appends `rejected-via-ValidationDecision`.
- `decide-read-back` shows that decision from `prw project info --decisions`.
- `decide-bad-target` refuses a target that is not a UUID.

## How to get to it (user POV)

- Run `prw project init PATH`, then `prw rank --project PATH` with two seeded fragments and a measured scale.
- Run `prw decide --project PATH --target JOIN_ID --decision reject`.
- Run `prw project info PATH --decisions`.
- Run `prw decide` again with `--target not-a-uuid`.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID`, `$CODE`, `$SCRATCH`, `$FRAGMENT_A_PATH`, and `$FRAGMENT_B_PATH`.
- Build a synthetic home and unset the variables that name extra roots:

```bash
SYNC_HOME="$SCRATCH/decide-home"
mkdir -p "$SYNC_HOME/AppData/Local"
unset PRW_SYNC_ROOTS OneDrive OneDriveConsumer OneDriveCommercial
export HOME="$SYNC_HOME" USERPROFILE="$SYNC_HOME" LOCALAPPDATA="$SYNC_HOME/AppData/Local"
```

- **Create the project.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature decide --entry "prw project init" --step init -- project init "$SCRATCH/decide-project"`. Exit code `0`. stderr is `No known sync folder detected. That does not make the folder safe.` `record` is `ProjectInit`. `schema_version` is `2`.
- **Rank into the project.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature decide --entry "prw rank --project" --step ranked -- rank --project "$SCRATCH/decide-project" --image piece-a "$FRAGMENT_A_PATH" --image piece-b "$FRAGMENT_B_PATH" --foreground-threshold 1 --code-version "$CODE" --pixels-per-mm 10 --uncertainty 0.1`. Exit code `0`. `record` is `physical_join_order`. `joins` has 10 objects. The first `epistemic_class` is `hypothesis`. Copy that first join `id` as `JOIN_ID`.
- **Reject that join.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature decide --entry "prw decide reject" --step reject -- decide --project "$SCRATCH/decide-project" --target "$JOIN_ID" --decision reject`. Exit code `0`. stderr is the same no-match line. `record` is `ValidationDecision`. `banner` is `Every join is a hypothesis. Rank 1 is not a mate.` `decision` is `reject`. `actor` is `local-operator`. `target_kind` is `join`. `epistemic_class` is `hypothesis`. `target_hypothesis_id` is `JOIN_ID`. `status_events` has one object, its `status` is `rejected-via-ValidationDecision`, and its `target_id` is `JOIN_ID`. The text does not contain `correct_join`.
- **Read the decision back.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature decide --entry "prw project info --decisions" --step decisions -- project info "$SCRATCH/decide-project" --decisions`. Exit code `0`. `decisions` has one object. `decision` is `reject`. `target_hypothesis_id` is `JOIN_ID`. `actor` is `local-operator`.
- **Refuse a bad target.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature decide --entry "prw decide bad target" --step bad-target -- decide --project "$SCRATCH/decide-project" --target not-a-uuid --decision accept`. Exit code `2`. stdout is empty. stderr contains `target is a UUID.`
- **Proof.** The evidence directory contains `init`, `ranked`, `reject`, `decisions`, and `bad-target`.

## Gotchas

- `--project` opens a project. It does not create one. `project init` and `rank --project` come first.
- This seeded project stores joins. It has no assembly row, so this drive's `status_events` has the join status and no `contested` event. `contested` is appended when an `assembly_hypothesis` row lists the rejected join.
- Accepting an assembly whose contained join is `rejected` or `rejected-via-ValidationDecision` exits `2` and writes no decision. This seeded project has no assembly to accept.
- Rank 1 in the rank print is a hypothesis. The banner on the decision says so.
- The home of the process selects the sync-folder check. A home left at the real account makes the warning depend on that account.
