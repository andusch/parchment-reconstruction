# Task ticket

- Status: Active. Andu approved NumPy, OpenCV, and SciPy on 29-30 December 2026 and required a real multi-fragment run with exact commands and actual output as the done gate.
- Phase: Pilot, after the review window

A **yes** on any stop-and-ask field means the ticket waits until an ADR and an explicit decision exist. Open questions are indexed in [OPEN_QUESTIONS.md](../docs/OPEN_QUESTIONS.md). The glossary is in [DATA_MODEL.md](../docs/DATA_MODEL.md#glossary).

## Title

Deliver real multi-fragment matching, pixel-space assembly, and visual assembly rendering, proven on a real RePAIR 2D_SOLVED group and on the DARPA `puzzle_small.tif` sheet.

## Phase

Pilot. [PILOT-14](PILOT-14.md) split multi-fragment sheets and recorded that `rank --sheet` on 22 DARPA strips takes 155 s in `pairwise_rigid_join` version 4, and that `assemble --project` refuses any project without a measured scale. This ticket removes both blockers.

## Problem

The version 4 joiner scores every edge pair with pure-Python contour residuals (155 s on 22 pieces). Version 5 (`prw.pairwise_join_v5`) improved the pose but is still pure Python and is not wired into the CLI. Pixel-space joins from `rank --sheet` or uncalibrated `rank --image` can never be assembled because `assemble --project` raises `MissingScale` without a measured `pixels_per_mm`. There is no way to render an assembled result for visual inspection.

## User or scientific outcome

An operator runs `prw rank --matcher v6` for a vectorized join ranking, `prw assemble --project --pixel-space` to assemble without inventing a millimetre scale, and `prw render-assembly --project DIR --out preview.png` to inspect the reconstruction visually. The full pipeline `rank -> assemble --pixel-space -> render-assembly -> decide -> export -> export-verify` succeeds on synthetic fixtures, on a real RePAIR 2D_SOLVED group, and on the DARPA sheet. Every join and assembly stays a hypothesis.

## Epistemic-class impact

No new class, producer, or text status. Joins and assemblies remain `hypothesis`. Pixel-space frames are `source_pixels` with unit `px`; no calibration row is written and no millimetre value is invented. The `page_frame` mm-suffixed columns hold pixel bounds for a pixel-space page frame; the cited frame's `unit` (`px`) and the parameter blob's `length_unit` (`px`) are the authoritative indicators. This is recorded in [ADR-0029](../docs/adr/0029-fast-matcher-pixel-assembly.md).

## Stop and ask

- Changes a public API: no. Command names and flags are unfrozen. `rank --matcher` defaults to `v4`, so existing behavior is unchanged.
- Changes the project format: no schema change and no migration. The `page_frame` column names are unchanged; their pixel-space semantics are documented in [ADR-0029](../docs/adr/0029-fast-matcher-pixel-assembly.md). Andu approved advancing directly to real multi-fragment reconstruction on 29-30 December 2026.
- Changes the privacy policy ([SECURITY_AND_PRIVACY.md](../docs/SECURITY_AND_PRIVACY.md)): no.
- Changes evidence semantics: no new class. The `PageFrame.create_for_pixels` path is a documented extension recorded in [ADR-0029](../docs/adr/0029-fast-matcher-pixel-assembly.md).

## Schema impact

None. Schema version 4 is unchanged. No migration and no migration tests are needed.

## Algorithm and benchmark impact

`pairwise_rigid_join` version 6 is new; the version 4 DARPA record (155 s) is the comparison baseline. `fragment_outline` stays version `2`. `pairwise_rigid_join` version 4 and version 5 stay intact. No `BenchmarkLabel` row is added or edited. Real-data results are public benchmark development runs, not Mangalia validation; [Q-SCI-15](../docs/OPEN_QUESTIONS.md#q-sci-15) stays open.

## New dependencies

None. SciPy (BSD-3-Clause) was approved and evaluated for descriptor
shortlisting, but its binary wheel fails to load on the development macOS
(malformed Mach-O, reproduced after clean reinstall), and NumPy broadcasting
covers the pairwise descriptor-distance computation. NumPy (BSD-3-Clause)
and OpenCV (Apache-2.0) were already dependencies under
[ADR-0027](../docs/adr/0027-opencv-sheet-split-fast-segment.md).

## New flags and commands

- `prw rank --matcher v4|v5|v6` (default `v4`)
- `prw assemble --project DIR --pixel-space` (with pixel page bounds flags)
- `prw render-assembly --project DIR --out preview.png [--assembly-id UUID]`

## Done gate

1. All four checks pass: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`, `uv run pytest -m "not slow"`.
2. A synthetic multi-fragment irregular-tear CLI test recovers true joins through `rank -> assemble --pixel-space -> render-assembly -> decide -> export -> export-verify`.
3. `assemble --project` without `--pixel-space` still reports `MissingScale` when no calibration exists; `--pixel-space` never writes a calibration row.
4. A real RePAIR 2D_SOLVED group (downloaded from Zenodo 15800029, kept outside the repo) runs the full pipeline with reported pose-aware recall@K, false-join rate, largest connected component, relative placement error, runtime, and peak memory.
5. The DARPA `puzzle_small.tif` (22 pieces) runs through the v6 matcher + pixel-space assembly + render + export, with runtime compared against the 155 s version 4 baseline.
6. Exact commands and actual output are recorded in `docs/pilot-fast-matcher-pixel-assembly.md`. Real data files and rendered real previews stay outside the repository.
