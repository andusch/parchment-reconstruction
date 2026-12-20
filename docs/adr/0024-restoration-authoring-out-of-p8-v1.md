# ADR 0024: Scholarly restoration authoring is out of P8 v1

- Status: Accepted
- Date: 2026-12-20

## Context

A `ScholarlyRestoration` holds supplied text in epistemic class `hypothesis`. The editorial convention is Leiden-style markers. The convention name is stored now. The marker text is filled at export time. No code on this checkout writes a `ScholarlyRestoration`. Andu accepted D12 on 2026-12-16: scholarly restoration authoring is out of P8 v1. ROADMAP P8 lists publishing an edition as a non-goal. This record is that scope decision. It does not write a restoration and does not write an export.

## Decision

P8 v1 does not author a scholarly restoration. No command, dock, or export path creates a `ScholarlyRestoration` row.

Export may serialize a restoration row that a later writer stored. While the table is empty, export records `editorial_convention: leiden`, fills no marker text, and writes no supplied letters.

A scholarly restoration, when one exists, still cites only hypotheses whose current status is not rejected and not contested. Supplied text stays on the restoration, in class `hypothesis`.

Authoring a restoration is a later phase. That later phase needs its own decision before a writer lands.

## Consequences

- P8 v1 export can proceed with an empty restoration table.
- Leiden marker text appears only when a stored restoration supplies the content to mark.
- [Q-SCI-15](../OPEN_QUESTIONS.md#q-sci-15) stays open. An export is not a claim that a reading or a join is historically correct.
- [ADR 0012](0012-export-types.md) stays Accepted.

## Related

- [DATA_MODEL.md](../DATA_MODEL.md#scholarlyrestoration)
- [PRD.md](../PRD.md)
- [ROADMAP.md](../ROADMAP.md#p8)
- [ADR 0012](0012-export-types.md)
- [Q-SCI-13](../DATA_MODEL.md#q-sci-13)
