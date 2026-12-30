# ADR 0029: Vectorized multi-fragment matcher, pixel-space assembly, and composite renderer

- Status: Accepted
- Date: 2026-12-30

## Context

[ADR-0027](0027-opencv-sheet-split-fast-segment.md) added OpenCV sheet
splitting and recorded that `rank --sheet` on the 22-strip DARPA sheet takes
155 s in `pairwise_rigid_join` version 4, because the scorer runs exhaustive
pure-Python all-pairs contour residuals. [ADR-0028](0028-rank-sheet-admission.md)
admitted split fragments to matching. `pairwise_rigid_join` version 5
(`prw.pairwise_join_v5`) replaced the chord pose with a least-squares contour
fit and an overlap penalty, but its inner loops are still pure Python and it
is not wired into the CLI. `prw assemble --project` refuses any project
without a measured `pixels_per_mm` calibration ([MissingScale](../DATA_MODEL.md)),
so the pixel-space joins that `rank --sheet` and uncalibrated `rank --image`
produce can never be assembled, rendered, or exported. Andu approved NumPy,
OpenCV, and SciPy on 29-30 December 2026 and required a real multi-fragment
run with exact commands and actual output as the done gate.

Three constraints shape the design. The `coordinate_frame.kind` CHECK
constraint admits exactly `source_pixels`, `fragment_local_mm`, and
`page_global_mm` (schema version 4), so a new frame kind would need a
migration. `PageFrame.create` refuses any frame whose kind is not
`page_global_mm`. Rule 6 requires a full provenance envelope on every derived
artifact, and rule 4 requires every join and assembly to stay a hypothesis.

## Decision

- `pyproject.toml` adds no new dependency. SciPy (BSD-3-Clause) was
  approved on 29-30 December 2026 and evaluated for rotation-invariant
  boundary-descriptor shortlisting (`scipy.spatial.distance.cdist`), but the
  published binary wheel fails to load on the development macOS
  (malformed Mach-O in `_spropack.cpython-312-darwin.so`, reproduced after a
  clean reinstall), and NumPy broadcasting covers the pairwise
descriptor-distance computation without it. NumPy (`>=2`, BSD-3-Clause) and
OpenCV (`opencv-python-headless`, Apache-2.0) were already dependencies
under [ADR-0027](0027-opencv-sheet-split-fast-segment.md) and are the only
analysis libraries the vectorized matcher uses.
- A new module `prw.pairwise_join_v6` implements `pairwise_rigid_join`
  version `6`. It keeps the version 5 least-squares pose and overlap penalty
  but vectorizes the inner loops with NumPy and OpenCV: arc-length resampling
  is a vectorized cumulative-sum interpolation, the rigid fit is a vectorized
  2D Kabsch, and polygon overlap area is measured by rasterizing both
  outlines with `cv2.fillPoly` and counting intersection pixels instead of
  pure-Python grid sampling. A coarse-to-fine gate computes a
  rotation-invariant turning-angle descriptor per edge contour, shortlists
  candidate edge pairs per fragment pair with a KD-tree query, and runs the
  expensive fit and overlap check only on the shortlist. Version 4
  (`prw.pairwise_join`) and version 5 (`prw.pairwise_join_v5`) stay intact as
  baselines. The algorithm is deterministic: `model_hash` is `absent` and
  `random_seed` is omitted.
- `prw assemble --project --pixel-space` runs the assembly search when the
  project has no measured scale. It never invents a millimetre scale. The
  shared page frame is a `source_pixels` coordinate frame (unit `px`) owned
  by a project-scoped id; the parameter blob records `length_unit` `px` and
  `calibration` `absent`. Overlap limits are enforced in square pixels.
  Rejected and invalidated joins are excluded; unplaced fragments and
  disconnected components are allowed; cycle consistency is enforced in
  pixels. Assemblies, poses, screening events, and status events are
  persisted so `prw decide`, `prw export`, and `prw export-verify` succeed.
  Without `--pixel-space`, `assemble --project` still reports `MissingScale`
  truthfully when no calibration exists.
- `PageFrame` gains a `create_for_pixels` classmethod that cites a
  `source_pixels` frame. The stored `page_frame` columns keep their historical
  `min_width_mm` / `max_width_mm` / `min_height_mm` / `max_height_mm` names
  because schema version 4 cannot rename them without a migration; for a
  pixel-space page frame those columns hold pixel bounds, and the cited
  coordinate frame's `unit` field (`px`) plus the run parameter blob's
  `length_unit` (`px`) are the authoritative semantic indicators. No
  millimetre value is stored or claimed. This column-name limitation is
  recorded here and in [PILOT-15](../../tasks/PILOT-15.md).
- A new module `prw.render_assembly` and a `prw render-assembly --project DIR
  --out preview.png` command composite the original fragment images (or sheet
  crops from stored outlines) onto a clean canvas at their assembled poses
  using OpenCV warping. The renderer reads only stored hypotheses and source
  bytes; it never draws ground truth into the assembled image. Rendered
  previews of real data stay outside the repository.
- `prw rank` gains `--matcher v4|v5|v6` (default `v4`, unchanged). The
  vectorized path is opt-in so existing benchmark records and run ids are
  not invalidated.

## Consequences

- `pairwise_rigid_join` version 6 is a new algorithm version with no previous
  local record at version 6; the version 4 record (155 s on the DARPA sheet)
  is the comparison baseline recorded in [PILOT-15](../../tasks/PILOT-15.md).
  No `BenchmarkLabel` row is added or edited. Solver code paths never read
  the BenchmarkLabel store.
- The `page_frame` mm-suffixed column names holding pixel bounds for a
  pixel-space page frame is a documented semantic stretch, accepted here to
  avoid a schema migration. A future schema version should rename them
  neutrally (for example `min_width` / `max_width` with the unit on the cited
  frame). This record does not change schema version 4.
- Every join and assembly remains epistemic class `hypothesis`. No accuracy
  claim follows from any run. [Q-SCI-15](../OPEN_QUESTIONS.md#q-sci-15) stays
  open; results are labeled public benchmark development runs, never Mangalia
  validation.
- Real dataset files (RePAIR, DARPA) and rendered real previews stay outside
  the repository and are never committed.

## Related

- [ADR 0027](0027-opencv-sheet-split-fast-segment.md)
- [ADR 0028](0028-rank-sheet-admission.md)
- [DATA_MODEL.md](../DATA_MODEL.md)
- [PILOT-15](../../tasks/PILOT-15.md)
- [PILOT-14](../../tasks/PILOT-14.md)
