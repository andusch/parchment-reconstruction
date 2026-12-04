# ADR 0016: Pixel-space review list

- Status: Accepted
- Date: 2026-12-04

## Context

[ADR 0015](0015-thin-review-window.md) froze the review sketch in `fragment_local_mm` and said it does not draw source pixels. The headless `prw rank` already ranks a pool in `source_pixels` when no scale is supplied: the pairwise envelope records `length_unit` `px`, calibration stays absent, and no millimetre scale is invented. The 2 December 1999.137 pixel-space rank used exactly that contract (`frame` `source_pixels`, `length_unit` `px`, `calibration` `absent`, `slice` `top_n`, `n` `10`, `hypothesis_count` `13824`). `prw-review` required a scale and defaulted `--pixels-per-mm` to `10.0`, so the window could not show that short list and silently invented a millimetre scale.

## Decision

`RankRequest.pixels_per_mm` and `RankRequest.uncertainty` are supplied together or both absent; a mixed pair and a non-zero `minimum_edge_length_mm` without a measured scale are refused at construction. Both absent, `load_ranked_joins` passes `None` to `ScaleLog.apply`, writes no `CalibrationObservation`, traces chords with `minimum_edge_length_px` in `source_pixels`, and ranks through the same `PairwiseJoinLog` and `physical_join_order` use cases as `prw rank`. `prw-review` defaults `--pixels-per-mm` and `--uncertainty` to absent, and an empty window field means absent. The placement sketch draws the anchor fragment's frame and names it: `fragment_local_mm` with a measured scale, `source_pixels` without one.

## Consequences

- The window lists a pixel-space top-N short list (like the 1999.137 case) with calibration absent and no millimetre scale invented; the pose translation stays in pixels.
- The millimetre path is unchanged when the scale pair is passed: its captions, list lines, and rank output are byte-identical to before.
- Joins stay epistemic class `hypothesis` in both frames. [Q-SCI-15](../OPEN_QUESTIONS.md#q-sci-15) still blocks any accuracy claim on a real manuscript.

## Related

- [ADR 0015](0015-thin-review-window.md)
- [ADR 0002](0002-three-coordinate-frames.md)
- [USAGE](../USAGE.md)
