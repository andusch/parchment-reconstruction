# ADR 0026: PNG and JPEG ingest with a Pillow decoder

- Status: Accepted
- Date: 2026-12-30

## Context

Ingest accepted only classic TIFF magic, so an RGBA PNG fragment dataset such as RePAIR 2D and a JPEG capture were refused as `UnsupportedMediaType` before their bytes were hashed. [ADR 0014](0014-stdlib-lossless-tiff.md) chose standard-library-only decoding for TIFF under [Q-ENG-05](../OPEN_QUESTIONS.md#q-eng-05), and that decision remains in force for TIFF. The product rule is unchanged: source bytes are immutable, a header resolution is not `pixels_per_mm`, and no accuracy claim follows from decoding a file. What changed is the accepted input class. Andu approved adding Pillow and NumPy, extending ingest and schema for PNG and JPEG, on 29-30 December 2026.

## Decision

- Ingest accepts three magics. Classic TIFF 4-byte `II*\x00` or `MM\x00*` records media type `image/tiff`. The PNG 8-byte signature `89 50 4E 47 0D 0A 1A 0A` records `image/png`. The JPEG 3-byte marker `FF D8 FF` records `image/jpeg`. Any other prefix, including BigTIFF, GIF, and WebP, is `UnsupportedMediaType`. Ingest hashes bytes, does not decode pixels, and never reads header PPI or DPI into calibration. The public helper `sniff_media_type` returns the media type or None.
- PNG and JPEG pixels are read by a new decoder module `src/prw/pillow_raster.py`. The decoder name is `pillow` and the decoder version is the installed `PIL.__version__` (13.0.0 in `uv.lock`). It uses Pillow and NumPy. Caps are 200,000 pixels per side, 400,000,000 pixels, and 1,000,000,000 decoded bytes, which covers the RGBA intermediate. Size caps are checked from the header before any pixel load, and Pillow DecompressionBomb signals map to the `oversized` failure.
- The decoder never reads DPI, PPI, EXIF, ICC, or orientation into anything. No header resolution becomes `pixels_per_mm`. Two files that differ only in a pHYs chunk decode to identical samples, and that is tested.
- Alpha is composited onto black per channel: `out = (channel * alpha + 127) // 255`. A fully transparent pixel becomes 0, the background for segmentation.
- Grayscale reduction uses the integer BT.601 weights `(19595, 38470, 7471)` with rounding bias 32768 and shift right 16, the same weights as `prw.lossless_tiff`. A PNG and a TIFF of the same visual content reduce to identical samples, and that is tested.
- Modes: `L` is identity, `1` expands to 0 or 255, `I;16` keeps the high byte, and `LA`, `RGB`, `RGBA`, and `P` map as the module docstring documents. Other modes, including CMYK and YCbCr JPEG, are refused.
- Failures are `RasterDecodeFailure` with kind `not_png_or_jpeg`, `oversized`, `corrupt`, or `unsupported_mode`. They are protocol results with no outline, no hypothesis, and no epistemic class. `read_pillow_header` reads width, height, and a color-space label without loading pixels.
- `color_space` labels written on `source_image` rows for PNG and JPEG: mode `1` is Bilevel, `L` is Grayscale, `LA` is GrayscaleAlpha, `I;16` is Grayscale16, `P` is Palette, `RGB` is RGB, and `RGBA` is RGBAlpha. TIFF rows keep the TIFF photometric label.
- `src/prw/segment.py` dispatches on the ingested media type. TIFF keeps the exact fixture-then-`lossless_tiff` path, so envelopes and run ids are byte-identical and all pre-existing TIFF tests are unchanged. PNG and JPEG go to the `pillow` decoder. The algorithm stays `fragment_outline` version `2`. Decode failures are wrapped in a provenance envelope at stage `decode`.
- `rank --project` writes `source_image` rows with the sniffed media type and the decoder's dimensions. `originals/` files stay named by content hash with no extension. `export` and `export-verify` are hash-based and unchanged.
- Schema version 4 widens the `source_image` `media_type` vocabulary to (`image/tiff`, `image/png`, `image/jpeg`). `migrate_3_to_4` rebuilds the `source_image` table because SQLite cannot alter a CHECK constraint. Rows are copied unchanged, the UPDATE and DELETE reject triggers are recreated, a `schema_migration` row `(4, 'migrate_3_to_4')` is recorded, and `user_version` becomes 4. Opening a version 1, 2, or 3 project migrates it to 4 and rewrites `manifest.json` `schema_version` to 4. A new project initializes at 4. `tests/test_migrate_3_to_4.py` proves a version 3 database upgrades with rows preserved and that the old CHECK refused an `image/png` insert before the migration.
- `pyproject.toml` adds `pillow>=11` (resolved 13.0.0, license MIT-CMU) and `numpy>=2` (resolved 2.4.6, license BSD-3-Clause) as runtime dependencies. The reason is PNG and JPEG decoding. This extends ADR 0014 for non-TIFF formats only; TIFF decoding stays standard-library under ADR 0014.
- JPEG is lossy. The immutable source bytes are the JPEG file, recorded as `image/jpeg`. This record makes no claim that a JPEG is a lossless master.
- The decoder name and version are recorded in every provenance envelope.
- `verify`, `segment`, `edge`, `rank`, `assemble`, `export`, and `export-verify` accept PNG and JPEG inputs with no conversion step. Pool images are `--image LABEL PATH` pairs. The Qt file dialogs in `prw-workbench` and `prw-review` offer `Images (*.tif *.tiff *.png *.jpg *.jpeg)`.

## Consequences

- TIFF inputs produce byte-identical envelopes and run ids, so no benchmark comparison is published for TIFF. PNG and JPEG are a new input class with no previous local record. No `BenchmarkLabel` row is added or edited, and `fragment_outline` stays version `2`.
- [Q-ENG-05](../OPEN_QUESTIONS.md#q-eng-05) stays closed for TIFF. This record does not reopen it; it decides the PNG and JPEG decoder separately.
- The HTR and line commands (`recognize`, `recognize-lines`, `detect-lines`) still decode TIFF only. A PNG there fails with a structured `TiffDecodeFailure`, not a crash.
- Multi-fragment single-sheet splitting (the `multiple_components` failure) is out of scope and is the next ticket.
- The pure-Python segmenter is slow on very large canvases, for example 6000x6000 pixels.
- No accuracy claim follows from decoding a PNG or JPEG. [Q-SCI-15](../OPEN_QUESTIONS.md#q-sci-15) stays open.
- The approval for these changes is recorded in [PILOT-13](../../tasks/PILOT-13.md), dated 29-30 December 2026.

## Related

- [ADR 0014](0014-stdlib-lossless-tiff.md)
- [ADR 0007](0007-project-persistence.md)
- [ADR 0004](0004-immutable-sources-and-provenance.md)
- [DATA_MODEL.md](../DATA_MODEL.md#sourceimage)
- [PILOT-13](../../tasks/PILOT-13.md)
