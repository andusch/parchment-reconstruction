# Task ticket

- Status: Active. Andu approved adding Pillow and NumPy, extending ingest and schema for PNG and JPEG, and requiring a real multi-fragment run as the done gate on 29-30 December 2026.
- Phase: Pilot, after the review window

A **yes** on any stop-and-ask field means the ticket waits until an ADR and an explicit decision exist. Open questions are indexed in [OPEN_QUESTIONS.md](../docs/OPEN_QUESTIONS.md). The glossary is in [DATA_MODEL.md](../docs/DATA_MODEL.md#glossary).

## Title

Add real PNG and JPEG ingest and decoding so multi-fragment PNG and JPEG datasets run end to end.

## Phase

Pilot. [PILOT-12](PILOT-12.md) connected the headless path for TIFF inputs. This ticket adds PNG and JPEG ingest and decoding on top of that path. It does not close P7 and it does not claim a reconstruction.

## Problem

Ingest accepted only classic TIFF magic, so an RGBA PNG fragment dataset such as RePAIR 2D and a JPEG capture were refused as `UnsupportedMediaType` before their bytes were hashed. No pixel command could decode PNG or JPEG. The `source_image` `media_type` CHECK constraint allowed only `image/tiff`, so no project could store a PNG or JPEG row.

## User or scientific outcome

An operator can pass PNG and JPEG files to `verify`, `segment`, `edge`, `rank`, `assemble`, `export`, and `export-verify` with no conversion step. A real multi-fragment RePAIR 2D PNG dataset runs end to end, and the run is recorded with commands, fragment count, runtime, and output. Every stored row keeps its provenance envelope, including the decoder name and version. Every join and assembly stays a hypothesis.

## Epistemic-class impact

no. A JPEG is recorded as `image/jpeg` and stays observed source bytes. A detected outline stays `interpretation` with producer `machine`. A join and an assembly stay `hypothesis`. No new epistemic class, producer, or text status is introduced.

## Stop and ask

- Changes a public API: no. Command names and flags are unchanged.
- Changes the project format: yes, approved. Schema version 4 widens the `source_image` `media_type` CHECK and adds `migrate_3_to_4` with migration tests. Andu approved this on 29-30 December 2026.
- Changes the privacy policy ([SECURITY_AND_PRIVACY.md](../docs/SECURITY_AND_PRIVACY.md)): no
- Changes evidence semantics (text status, epistemic class, or the meaning of a hypothesis): no new class. JPEG is recorded as `image/jpeg` and stays observed source bytes. No new epistemic class, producer, or text status is introduced.

## Schema impact

Schema version 4. `migrate_3_to_4` rebuilds the `source_image` table because SQLite cannot alter a CHECK constraint. Rows are copied unchanged, the UPDATE and DELETE reject triggers are recreated, a `schema_migration` row `(4, 'migrate_3_to_4')` is recorded, and `user_version` becomes 4. Opening a version 1, 2, or 3 project migrates it to 4 and rewrites `manifest.json` `schema_version` to 4. A new project initializes at 4.

## Algorithm and benchmark impact

`fragment_outline` stays version `2`. TIFF inputs produce byte-identical envelopes and run ids, so no benchmark comparison is published for TIFF. PNG and JPEG are a new input class with no previous local record. No `BenchmarkLabel` row is added or edited.

## New dependencies

- `pillow>=11` (resolved 13.0.0, license MIT-CMU)
- `numpy>=2` (resolved 2.4.6, license BSD-3-Clause)

Reason: PNG and JPEG decoding. [ADR-0014](../docs/adr/0014-stdlib-lossless-tiff.md) remains in force for TIFF, which keeps its standard-library decoders.

## New flags

none.

## Acceptance criteria

- [ ] Ingest accepts three magics: classic TIFF `II*\x00` or `MM\x00*` as `image/tiff`, the PNG 8-byte signature `89 50 4E 47 0D 0A 1A 0A` as `image/png`, and the JPEG 3-byte marker `FF D8 FF` as `image/jpeg`. Any other prefix, including BigTIFF, GIF, and WebP, is `UnsupportedMediaType`. TIFF behavior is byte-identical, and all pre-existing TIFF tests are unchanged.
- [ ] The `pillow` decoder enforces its caps (200,000 pixels per side, 400,000,000 pixels, 1,000,000,000 decoded bytes) from the header before any pixel load, composites alpha onto black per channel, reduces color with the same integer BT.601 weights as `lossless_tiff`, and reads no header resolution into calibration. Failures are structured `RasterDecodeFailure` kinds: `not_png_or_jpeg`, `oversized`, `corrupt`, `unsupported_mode`.
- [ ] An RGBA PNG with a transparent background segments into one outline.
- [ ] Schema version 4 ships with `migrate_3_to_4` and migration tests proving a version 3 database upgrades with rows preserved and that the old CHECK refused an `image/png` insert before the migration.
- [ ] `verify`, `segment`, `edge`, `rank`, `assemble`, `export`, and `export-verify` work on PNG and JPEG inputs with no conversion step.
- [ ] The Qt file dialogs in `prw-workbench` and `prw-review` offer `Images (*.tif *.tiff *.png *.jpg *.jpeg)`.
- [ ] Synthetic end-to-end CLI tests run on PNG and JPEG sets.
- [ ] A real multi-fragment RePAIR 2D PNG run is recorded with commands, fragment count, runtime, and output.

## Tests

Synthetic fixtures only, through the real CLI entry point (`python -m prw.cli`). PNG and JPEG sets are verified, segmented, edged, ranked, assembled, exported, and export-verified, and a version 3 database upgrades through `migrate_3_to_4` with rows preserved. No read of `data/`, `scans/`, `real_data/`, or model weights.

## Provenance effects

Every derived artifact keeps its envelope: source hashes, the full parameter blob and its SHA-256, algorithm name and version, model hash, code version, and decoder name and version. For PNG and JPEG inputs the decoder name is `pillow` and the decoder version is the installed Pillow version. TIFF inputs keep `synthetic_uncompressed_tiff` version `1` or `lossless_tiff` version `1`. Decode failures are wrapped in a provenance envelope at stage `decode`. `random_seed` is omitted for deterministic algorithms. `rank --project` writes `source_image` rows with the sniffed media type and the decoder's dimensions. `originals/` files stay named by content hash with no extension.

## Non-goals

- Multi-fragment single-sheet splitting (the `multiple_components` failure). That is the next ticket.
- The HTR and line commands (`recognize`, `recognize-lines`, `detect-lines`) on PNG or JPEG. They still decode TIFF only, and a PNG there fails with a structured `TiffDecodeFailure`, not a crash.
- Any accuracy claim on real images. [Q-SCI-15](../docs/OPEN_QUESTIONS.md#q-sci-15) stays open. Rank 1 stays a hypothesis.
- No change to TIFF decoding, envelopes, or run ids.
- The agent does not download or read any real dataset. The real multi-fragment run record is produced from the operator's local files.

## Open questions this depends on

[Q-SCI-15](../docs/OPEN_QUESTIONS.md#q-sci-15) stays open. [Q-ENG-05](../docs/OPEN_QUESTIONS.md#q-eng-05) stays closed by [ADR-0014](../docs/adr/0014-stdlib-lossless-tiff.md) for TIFF, and [ADR-0026](../docs/adr/0026-png-jpeg-ingest.md) decides the PNG and JPEG decoder. [Q-ENG-01](../docs/OPEN_QUESTIONS.md#q-eng-01) stays closed by ADR-0007.
