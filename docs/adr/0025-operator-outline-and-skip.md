# ADR 0025: Operator outline without a machine predecessor, and the skip flag

- Status: Accepted
- Date: 2026-12-29
- Extends: [ADR 0013](0013-human-outline-correction.md)

## Context

[ADR 0013](0013-human-outline-correction.md) decides that a human correction
of a machine outline is a new `FragmentOutlineRevision` with producer
`human`, class `interpretation`, a null `run_id`, `operator_id` and
`session_id` set, and `supersedes_id` citing the machine revision. It
describes the case where a machine outline exists.

The headless pilot path meets two cases ADR 0013 does not name. First, an
operator can supply a polygon for a fragment whose segmentation failed, so
there is no machine revision to supersede. Second, one failed mask stops the
whole pool, so an operator needs an explicit opt-in to skip that fragment
and continue with the rest.

## Decision

- An operator-supplied polygon is stored as a `FragmentOutlineRevision` with
  `producer: human`, `epistemic_class: interpretation`, a null `run_id`, no
  machine envelope, and `operator_id` and `session_id` set. This is the same
  row shape ADR 0013 decides.
- When a machine outline exists for that fragment, the human row sets
  `supersedes_id` citing it. The machine row stays. Its edges and the joins
  that cite them are invalidated in the same write, as ADR 0013 and
  DATA_MODEL.md already specify.
- When segmentation failed for that fragment, the human row is stored with
  no `supersedes_id`. There is no machine predecessor. The failed
  segmentation run stays stored under its own id with its `attempt_id`.
  The human outline is not a retry of that run and does not re-type it.
- The polygon is supplied in `source_pixels`. `scale` and `edge_chord`
  consume it in both the pixel frame and, after a caller-supplied scale, the
  `fragment_local_mm` frame. Their runs keep their own envelopes citing the
  source hash. A human outline is not a `FragmentExtent`.
- An opt-in flag on `rank` skips a fragment whose mask fails segmentation.
  Each skipped fragment and its failure kind are reported. Without the flag
  the pool still stops on the first failed mask. Decode and integrity
  failures still stop the run; the flag applies only to `FailedSegmentation`.

## Consequences

- [Q-PRD-08](../OPEN_QUESTIONS.md#q-prd-08) stays closed by ADR 0013. This
  ADR adds the no-predecessor case; it does not reopen that question.
- An accuracy claim against human outlines remains blocked by
  [Q-SCI-17](../OPEN_QUESTIONS.md#q-sci-17).
- The approval for these CLI and storage changes is recorded in
  [PILOT-12](../../tasks/PILOT-12.md), dated 29 December 2026.

## Related

- [ADR 0013](0013-human-outline-correction.md)
- [ADR 0006](0006-append-only-hypotheses.md)
- [DATA_MODEL.md](../DATA_MODEL.md#fragmentoutlinerevision)
- [PILOT-12](../../tasks/PILOT-12.md)
