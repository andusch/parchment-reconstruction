# Task ticket

- Status: Active. Andu approved the CLI and storage changes in this brief on 29 December 2026.
- Phase: Pilot, after the review window

A **yes** on any stop-and-ask field means the ticket waits until an ADR and an explicit decision exist. Open questions are indexed in [OPEN_QUESTIONS.md](../docs/OPEN_QUESTIONS.md). The glossary is in [DATA_MODEL.md](../docs/DATA_MODEL.md#glossary).

## Title

Connect the headless path so a handful of 2D fragment images go from import through outlines, bounded joins, review, and assembly to a verified export.

## Phase

Pilot. [PILOT-11](PILOT-11.md) is Blocked on real-file segmentation. This ticket connects the existing headless commands into one stored path. It does not close P7 and it does not claim a reconstruction.

## Problem

One failed mask stops the whole pool (`cli._pool`). A human outline cannot supersede a machine outline through the CLI, and `scale` and `edge_chord` reject human outlines. `pairwise_rigid_join` v4 stores every candidate; the existing `--n` flag only limits what is printed. `prw assemble` recomputes joins from images, ignores stored decisions, and stores nothing. No code writes `source_image` rows.

## User or scientific outcome

An operator can run one copy-pasteable command block on a handful of fragment images: verify, project init, rank into a project with a candidate cap, decide, assemble from what the project stores, export, and export-verify. A human outline can supersede a machine outline or stand in when segmentation failed. A fragment whose mask fails can be skipped explicitly. Every stored row keeps its provenance envelope. Every join and assembly stays a hypothesis.

## Epistemic-class impact

no. A human outline is `interpretation` with producer `human`, as ADR 0013 already decides. A join and an assembly stay `hypothesis`. Acceptance writes a validation decision and does not re-type the reading. No new epistemic class, producer, or text status is introduced.

## Stop and ask

- Changes a public API: no. Command names and flags stay unfrozen. The new flags are the same kind of unfrozen flag as `--enclosed-background-treatment`. Andu approved these CLI and storage changes on 29 December 2026.
- Changes the project format: no. No new table and no new column. `source_image` uses its existing columns. `fragment_outline_revision` uses its existing `producer`, `operator_id`, `session_id`, and `supersedes_id` columns.
- Changes the privacy policy ([SECURITY_AND_PRIVACY.md](../docs/SECURITY_AND_PRIVACY.md)): no
- Changes evidence semantics (text status, epistemic class, or the meaning of a hypothesis): no

## Schema impact

none. No migration. `source_image` rows use the columns schema version 3 already defines. Operator outlines use the existing `fragment_outline_revision` columns.

## Algorithm and benchmark impact

`pairwise_rigid_join` stays version `4`. The optional cap only limits how many candidates per fragment pair are stored; it does not change v4 scores or poses. The cap and its policy are recorded in the parameter blob. With the cap omitted the output is unchanged, so the default path is not an algorithm change and no benchmark comparison is published. No `BenchmarkLabel` row is added or edited. `fragment_outline` stays version `2`. `edge_chord` stays version `1`. `rigid_assembly_search` stays version `4`.

## New dependencies

none.

## New flags

- `rank --outline LABEL=POLYGON_FILE` — supply an operator polygon for one image label, in source pixels. Repeat for each outline. Requires `--operator-id` and `--session-id`.
- `rank --operator-id TEXT` — operator id recorded on a human outline.
- `rank --session-id TEXT` — session id recorded on a human outline.
- `rank --skip-failed-mask` — opt in to skipping a fragment whose mask fails segmentation. Each skipped fragment and its failure are reported. Without the flag, behavior is unchanged. Decode and integrity failures still stop the run.
- `rank --max-candidates-per-pair K` — store at most K candidates per fragment pair, chosen by the existing v4 order and tie-break. Recorded in the parameter blob. Omit for unchanged output.
- `assemble --project PATH` — assemble from the joins, outlines, scale, and decisions the project already stores, instead of recomputing joins from images. Without `--project`, `assemble` behaves as before.

## Acceptance criteria

- [ ] `rank --project` writes one `source_image` row per imported image using the existing columns. Rerunning does not fail on or duplicate an existing row. Dimensions and color space come from the file. `face` and `protocol_version` stay `unknown` unless the operator states them. `group_scan` is true only when the operator says so. Source URL and licence stay in the operator sidecar; no columns are added.
- [ ] `rank --outline LABEL=FILE --operator-id O --session-id S` stores a `fragment_outline_revision` with producer `human`, class `interpretation`, no machine envelope, and `operator_id` and `session_id` set. When a machine outline exists it is superseded. When segmentation failed the human outline is stored with no predecessor and the failed run is kept. Invalid polygons are rejected.
- [ ] `scale` and `edge_chord` consume a human outline in both `source_pixels` and `fragment_local_mm` frames. Their runs keep their own envelopes citing the source hash.
- [ ] `rank --skip-failed-mask` reports each skipped fragment and its failure and continues with the rest. Without the flag, one failed mask still stops the pool. Decode and integrity failures still stop the run.
- [ ] `rank --max-candidates-per-pair K` stores at most K candidates per fragment pair, chosen by the existing v4 order and tie-break. K and the policy are recorded in the parameter blob. With the cap omitted, output is unchanged.
- [ ] `assemble --project PATH` uses the joins, outlines, scale, and decisions stored in the project. Rejected and invalidated joins are excluded. Accepted and deferred joins remain hypotheses. The assembly run, assemblies, poses, screening events, and a proposed status event for each stored assembly are persisted, so `prw decide` can accept, reject, or defer a stored assembly.
- [ ] When the project has no measured scale, `assemble --project` reports that clearly and stores no placement. Scale is never derived from header PPI, catalogue sizes, or defaults.
- [ ] `commit_placement_revision` does not store an earlier assembly without a status event. A test reproduces the earlier behavior and the fix.
- [ ] `assemble` without `--project` behaves as before.
- [ ] One copy-pasteable command block is added to [pilot-cma-1999-137.md](../docs/pilot-cma-1999-137.md) for Andu to run himself on the three Cleveland 1999.137 TIFFs. It is not run by the agent.

## Tests

Synthetic fixtures only, through the real CLI entry point (`python -m prw.cli`). Images, `rank --project`, `decide`, `assemble --project`, `export`, and `export-verify` succeed, and the export holds source, outline, join, decision, assembly, and status rows. A rejected join that was previously used is not used by the next assembly. A stored assembly can be deferred with `prw decide`. A fragment whose mask fails proceeds with a supplied outline, in pixel and millimetre frames; without one, the opt-in flag reports it and the rest continue. No pair has more than K stored candidates. No read of `data/`, `scans/`, `real_data/`, TIFF sources, or model weights.

## Provenance effects

Every derived artifact keeps its envelope: source hashes, the full parameter blob and its SHA-256, algorithm name and version, model hash, code version, and decoder name and version. `random_seed` is omitted for deterministic algorithms. A human outline has no machine envelope; its id is the UUIDv5 over the fragment, the superseded revision, the operator, the session, and the polygon, as ADR 0013 decides. The candidate cap records K and the policy in the join run's parameter blob.

## Non-goals

- No new dependency, schema migration, matcher tuning, evidence states, abstention, UI, HTR, or Vesuvius work.
- No real-manuscript accuracy claim (Q-SCI-15 stays open). No Mangalia validation claim. Rank 1 stays a hypothesis.
- No change to `fragment_outline` v2 or the 8-row damage matrix behavior.
- No new planning document. The approval is recorded in this ticket.
- The Cleveland 1999.137 command block is written for Andu to run himself. The agent does not run it and does not read the real TIFFs.

## Open questions this depends on

[Q-SCI-10](../docs/OPEN_QUESTIONS.md#q-sci-10) and [Q-SCI-15](../docs/OPEN_QUESTIONS.md#q-sci-15) stay open. [Q-ENG-01](../docs/OPEN_QUESTIONS.md#q-eng-01) stays closed by ADR-0007. ADR 0013 is extended by [ADR 0025](../docs/adr/0025-operator-outline-and-skip.md) for the case where segmentation failed and the human outline has no machine predecessor.
