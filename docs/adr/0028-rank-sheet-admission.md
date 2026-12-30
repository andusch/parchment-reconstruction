# ADR 0028: rank --sheet admits split fragments to matching in memory and stores them as detected

- Status: Accepted
- Date: 2026-12-30

## Context

[ADR-0027](0027-opencv-sheet-split-fast-segment.md) added `sheet_split` and
`prw split-sheet`. The recorded gate ([pilot-sheet-split.md](../pilot-sheet-split.md))
then ranked the split pieces by re-segmenting bounding-box crops, and 20 of 22
DARPA strips were dropped: 18 crops fail `multiple_components` because their
crops contain small foreground specks (measured 1 to 464 px, attributed pixel
by pixel to the 134 sub-minimum components the split excluded; exactly one
crop also caught a 123 px sliver of a neighboring strip) and 2 fail `hole`
because interior ink encloses background. The single-fragment segmenter has no
minimum-area filter, so any speck inside a crop fails it. Only 2 pieces were
ranked. The operator asked for `prw rank --sheet`: feed the split's outer
contours directly into `edge_chord` and `pairwise_rigid_join` version 4
without re-segmenting crops, preserving each component's deterministic
fragment id and the link to the single `group_scan` source row.

Two constraints shape the design. Matching admits only `catalogued` and
`confirmed` fragments ([DATA_MODEL.md](../DATA_MODEL.md), Fragment), and a
split produces machine-proposed `detected` fragments. `ProjectStore.insert`
refuses the same row id with different bytes, so `split-sheet --project` and
`rank --sheet --project` must write identical fragment rows for either command
order to work on one project.

## Decision

- `prw rank --sheet IMAGE` runs `sheet_split` in memory with the same
  parameters `split-sheet` takes, traces each kept outer contour with
  `edge_chord` (`minimum_edge_length_px` 0.0, `source_pixels`), and proposes
  `pairwise_rigid_join` version 4 candidates on that pool. No bounding-box
  crop is re-segmented, so specks inside a crop and enclosed ink cannot drop
  a kept piece. `--max-candidates-per-pair`, `--decision`, `decide`, `export`,
  and `export-verify` work unchanged.
- Matching still admits only `catalogued` and `confirmed` fragments. The
  proposal runs on confirmed in-memory copies of the pool entries
  (`Fragment.confirm()`; status is not an id input, so ids, scores, and poses
  are unchanged). The stored fragment rows keep the split's `detected`
  status, because no human reviewed the detection and storing `confirmed`
  would fabricate a review. Content-derived rows (fragments, outlines,
  frames, runs, the source row) are therefore byte-identical between
  `split-sheet --project` and `rank --sheet --project`, and either command
  order works on one project. Status events append with random ids, so the
  two orders produce different `status_event` tables; that is append-only
  behavior, not a conflict.
- With `--project`, the command writes the split (one `group_scan` source row
  citing the first kept fragment as the documented placeholder, Q-PRD-04
  stays open) and then the rank session, whose cited hashes all reduce to the
  single sheet hash.
- The rank traces in `source_pixels`. Scale flags, `--outline`,
  `--operator-id`, `--session-id`, `--skip-failed-mask`, segmentation
  treatment flags, and `--minimum-edge-length-mm` are refused with `--sheet`.
  `--expected` applies only to `--sheet`; the image-pool path refuses it, which
  preserves the pre-change contract where `rank --image` had no such flag.
- `--image` is no longer parser-required on `rank` (the handler validates
  that one of `--image` or `--sheet` is present), the same pattern
  `_add_assemble_arguments` already uses for `assemble`. The old positional
  rank syntax is still refused, now as `unrecognized arguments`.

## Consequences

- A stored sheet rank is not re-derivable from the stored rows alone: a
  re-rank that read only the stored `detected` fragment rows would admit none
  of them under the matching rule. Re-ranking re-derives the pool from the
  source image through `rank --sheet`, which is deterministic for the same
  inputs and parameters. This admission path is the recorded exception to
  reading matching eligibility back from stored rows, and it is the reason
  this ADR exists.
- `rank --image` stores machine-segmented fragments as `confirmed`
  (pre-existing convention, unchanged here), so the two rank paths write
  different `identification_status` values for machine detections. Aligning
  them is an open evidence-semantics question for the operator, not changed
  in this record.
- Every join remains a hypothesis. No accuracy claim follows.
