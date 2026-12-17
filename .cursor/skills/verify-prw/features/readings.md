# Record a human reading

- Status: Active
- Phase: P6 is in progress. P0 through P5 are Done. P7 has a review window and a workbench window and does not meet its exit criteria. P8 is not started.

`prw readings add` appends a human reading in a project. `prw readings list` prints the readings that project stores. The class is `interpretation`. The producer is `human`. There is no run. Text status is `human_read` or `unclear`. Accepting the reading appends a validation decision and does not rewrite the row. Readings are unranked. No accuracy claim is made on real manuscripts.

## Sub-features

- `readings-add` appends one human reading with `human_read` and `unclear` graphemes.
- `readings-list` prints that reading with class, producer, and text status, and no validation word yet.
- `readings-accept` records accept and lists `validation accept` beside the same text status.
- `readings-refuse` refuses `missing` and a repeated reading, and writes no extra row for either.

## How to get to it (user POV)

- Run `prw project init PATH`.
- Run `prw readings add` with an anchor, a session id, a frame id, one ink region, and two graphemes.
- Run `prw readings list`.
- Run `prw decide --decision accept` on the printed reading id.
- Run `prw readings list` again.
- Run `prw readings add` with text status `missing`, then repeat the first add.

## Driving it with verify-prw

Preconditions:

- Doctor prints `prw-verify doctor ok` for this run.
- `exports` has set `$RUN_ID` and `$SCRATCH`.
- Build a synthetic home and unset the variables that name extra roots:

```bash
SYNC_HOME="$SCRATCH/readings-home"
mkdir -p "$SYNC_HOME/AppData/Local"
unset PRW_SYNC_ROOTS OneDrive OneDriveConsumer OneDriveCommercial
export HOME="$SYNC_HOME" USERPROFILE="$SYNC_HOME" LOCALAPPDATA="$SYNC_HOME/AppData/Local"
```

- **Create the project.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature readings --entry "prw project init" --step init -- project init "$SCRATCH/readings-project"`. Exit code `0`. stderr is `No known sync folder detected. That does not make the folder safe.` `record` is `ProjectInit`. `schema_version` is `2`.
- **Add a human reading.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature readings --entry "prw readings add" --step add -- readings add --project "$SCRATCH/readings-project" --anchor 00000000-0000-4000-8000-000000000010 --script Grek --language grc --session-id session-1 --frame-id 00000000-0000-4000-8000-000000000011 --ink-region "0,0;1,0;1,1" --grapheme "α=human_read" --grapheme "β=unclear" --recorded-at 2026-12-17T12:00:00Z`. Exit code `0`. stderr is the same no-match line. `record` is `ReadingHypothesis`. `banner` is `Machine reading, interpretation, not validated. No accuracy claim on real manuscripts.` `ranking` is `unranked: no `htr` score`. `producer` is `human`. `epistemic_class` is `interpretation`. `operator_id` is `local-operator`. `session_id` is `session-1`. `text` is `αβ`. `text_line_id` is absent. `run_id` is absent. `graphemes` has two objects. Their `text_status` values are `human_read` and `unclear`. Their `producer` is `human`. Their `epistemic_class` is `interpretation`. `status_events` has three objects, each `status` is `proposed`, and each `actor` is `local-operator`. `line` contains `class interpretation`, `producer human`, and `text status human_read unclear`. The text does not contain `run_id`. Copy `id` as `READING_ID`.
- **List the reading.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature readings --entry "prw readings list" --step list -- readings list --project "$SCRATCH/readings-project" --anchor 00000000-0000-4000-8000-000000000010`. Exit code `0`. `record` is `ReadingList`. `ranking` is `unranked: no `htr` score`. `readings` has one object. `id` is `READING_ID`. `producer` is `human`. `epistemic_class` is `interpretation`. `text_status` is `human_read` then `unclear`. `validation` is absent. `line` contains `class interpretation`, `producer human`, and `text status human_read unclear`.
- **Accept the reading.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature readings --entry "prw decide accept" --step accept -- decide --project "$SCRATCH/readings-project" --target "$READING_ID" --decision accept --comment "keep the human reading"`. Exit code `0`. `record` is `ValidationDecision`. `decision` is `accept`. `target_kind` is `reading`. `epistemic_class` is `interpretation`. `actor` is `local-operator`. `status_events` is empty. `comment` is `keep the human reading`.
- **List the validation beside the text status.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature readings --entry "prw readings list accepted" --step accepted -- readings list --project "$SCRATCH/readings-project"`. Exit code `0`. `readings` has one object. `id` is `READING_ID`. `validation` is `accept`. `text_status` is still `human_read` then `unclear`. `epistemic_class` is `interpretation`. `producer` is `human`. `line` contains `text status human_read unclear` and `validation accept`.
- **Refuse a missing status.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature readings --entry "prw readings add missing" --step missing -- readings add --project "$SCRATCH/readings-project" --anchor 00000000-0000-4000-8000-000000000010 --script Grek --language grc --session-id session-2 --frame-id 00000000-0000-4000-8000-000000000011 --ink-region "0,0;1,0;1,1" --grapheme "α=missing" --recorded-at 2026-12-17T12:00:00Z`. Exit code `2`. stdout is empty. stderr contains `missing is not a grapheme status`.
- **Refuse a repeat.** Run `uv run python .cursor/skills/verify-prw/verify_prw.py run --run "$RUN_ID" --feature readings --entry "prw readings add repeat" --step repeat -- readings add --project "$SCRATCH/readings-project" --anchor 00000000-0000-4000-8000-000000000010 --script Grek --language grc --session-id session-1 --frame-id 00000000-0000-4000-8000-000000000011 --ink-region "0,0;1,0;1,1" --grapheme "α=human_read" --grapheme "β=unclear" --recorded-at 2026-12-17T12:00:00Z`. Exit code `2`. stdout is empty. stderr contains `inserted once`.
- **Proof.** The evidence directory contains `init`, `add`, `list`, `accept`, `accepted`, `missing`, and `repeat`.

## Gotchas

- `--project` opens a project. It does not create one. `project init` comes first.
- The operator is `local-operator`. There is no operator-name flag.
- One `--ink-region` applies to every grapheme. The quotes keep the semicolons in one argument.
- Accept writes a decision. It does not change `text_status`, `producer`, or `epistemic_class`, and it does not append a status event.
- The list says readings are unranked because no `htr` score is stored. Rank 1 is not a category on this command.
- The home of the process selects the sync-folder check. A home left at the real account makes the warning depend on that account.
