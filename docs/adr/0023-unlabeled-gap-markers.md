# ADR 0023: Export emits unlabeled gap markers

- Status: Accepted
- Date: 2026-12-20

## Context

[Q-SCI-13](../DATA_MODEL.md#q-sci-13) asked what a `GapRegion` denotes: absent support, absent ink, or an editorial lacuna. `missing` is not a grapheme status. A gap is a `GapRegion` on a page hypothesis, with geometry, extent, and uncertainty. The stored schema stores no separate label for those three situations. P8 needs a closed export rule before it emits lacunae as a distinct label. Andu accepted D12 on 2026-12-16: export emits unlabeled gap markers only. This record is that evidence-semantics decision for export. It does not write a `GapRegion` and does not write an export.

## Decision

When export includes a stored `GapRegion`, it emits an unlabeled gap marker. The marker carries the stored geometry, extent, uncertainty, frame, assembly, producer, and epistemic class `hypothesis`. It carries no label that the gap is absent support, absent ink, or an editorial lacuna.

Export does not emit a grapheme status `missing`. Export does not invent a gap row. An empty `gap_region` table stays empty.

This record does not decide whether a later schema stores the three-way distinction on `GapRegion`. [Q-SCI-13](../OPEN_QUESTIONS.md#q-sci-13) stays open for that storage question. P8 export may emit unlabeled gap markers while that storage question stays open.

## Consequences

- The P8 block on emitting lacunae as a distinct label is lifted for unlabeled markers.
- [Q-SCI-13](../OPEN_QUESTIONS.md#q-sci-13) stays open for storing the distinction.
- P5 still does not emit a grapheme status `missing`.
- [ADR 0012](0012-export-types.md) stays Accepted. Neither export type collapses epistemic class, text status, or hypothesis labels into one transcription.

## Related

- [Q-SCI-13](../DATA_MODEL.md#q-sci-13)
- [DATA_MODEL.md](../DATA_MODEL.md#gapregion)
- [ADR 0012](0012-export-types.md)
- [Q-SCI-06](../DATA_MODEL.md#q-sci-06)
