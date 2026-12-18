# ADR 0017: Canvas edits are new placement revisions

- Status: Accepted
- Date: 2026-12-09

## Context

[Q-PRD-09](../OPEN_QUESTIONS.md#q-prd-09) asked whether a working reconstruction is a named selection or only a set of validation decisions. One option was worded "a mutable canvas that edits placements in place." [ADR 0006](0006-append-only-hypotheses.md) is accepted. Its rejected option was mutable hypothesis rows that replace the polygon or the pose in place. A canvas that overwrote a stored pose would contradict that ADR. Andu decided on 9 December 2026 (Asia/Hong_Kong).

## Decision

The canvas can be edited. Each move is a new revision that cites the earlier placement. The earlier placement stays. The citation is the `supersedes_id` link [ADR 0006](0006-append-only-hypotheses.md) already requires for a revision. Epistemic class of a placement stays `hypothesis`.

This decision is that clarification. It is not the option wording "a mutable canvas that edits placements in place" standing alone. In-place overwrite of a stored pose is not adopted. [ADR 0006](0006-append-only-hypotheses.md) stays in force and is not superseded.

This record does not implement the canvas, does not add a project-format field, and does not close [Q-ENG-01](../OPEN_QUESTIONS.md#q-eng-01). [ADR 0007](0007-project-persistence.md) later closes that question.

## Consequences

- [Q-PRD-09](../OPEN_QUESTIONS.md#q-prd-09) is closed.
- Pilot-05 still records validation decisions only and does not edit a placement.
- P7's working canvas is not implemented by this record. The workbench records a canvas move as a new assembly hypothesis. P7's official exit criteria are met.
- A stored pose is replaced only by writing a new revision beside it.

## Related

- [ADR 0006](0006-append-only-hypotheses.md)
- [ADR 0003](0003-evidence-classes-and-ranked-hypotheses.md)
- [DATA_MODEL.md](../DATA_MODEL.md#rigidtransform)
- [Q-PRD-09](../OPEN_QUESTIONS.md#q-prd-09)
- [Q-ENG-01](../OPEN_QUESTIONS.md#q-eng-01)
