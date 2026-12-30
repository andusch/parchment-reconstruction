"""Synthetic PNG and JPEG decoding through Pillow and numpy.

Every fixture is generated in code with Pillow and numpy. No real image,
scan, or manuscript file is read.
"""

import io
import struct
import zlib

import numpy as np
import PIL
import pytest
from PIL import Image

from prw.fixture_tiff import read_fixture_tiff, write_fixture_tiff
from prw.lossless_tiff import read_lossless_tiff
from prw.pillow_raster import (
    DECODER_NAME,
    DECODER_VERSION,
    PNG_MAGIC,
    PillowHeader,
    PillowRaster,
    RasterDecodeFailure,
    read_pillow_header,
    read_pillow_raster,
)


def _png(image: Image.Image, **kwargs: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", **kwargs)
    return buffer.getvalue()


def _jpeg(image: Image.Image, **kwargs: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", **kwargs)
    return buffer.getvalue()


def _tiff(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="TIFF", compression="raw")
    return buffer.getvalue()


def _luma(red: int, green: int, blue: int) -> int:
    """The integer BT.601 reduction, as documented in prw.lossless_tiff."""
    return (19595 * red + 38470 * green + 7471 * blue + 32768) >> 16


def _composite(channel: int, alpha: int) -> int:
    """The documented alpha rule: out = (channel * alpha + 127) // 255."""
    return (channel * alpha + 127) // 255


def _chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _png_with_ihdr(width: int, height: int) -> bytes:
    """A PNG whose IHDR declares the dimensions, with no pixel data."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return PNG_MAGIC + _chunk(b"IHDR", ihdr) + _chunk(b"IEND", b"")


def test_grayscale_png_round_trip() -> None:
    samples = bytes([0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 255])
    image = Image.fromarray(np.frombuffer(samples, dtype=np.uint8).reshape(3, 4), "L")
    result = read_pillow_raster(_png(image), "image/png")
    assert isinstance(result, PillowRaster)
    assert (result.width, result.height) == (4, 3)
    assert result.samples == samples
    assert result.decoder_name == DECODER_NAME == "pillow"
    assert result.decoder_version == DECODER_VERSION == PIL.__version__
    assert not hasattr(result, "pixels_per_mm")
    # A bytearray payload is accepted and left unchanged.
    presented = bytearray(_png(image))
    snapshot = bytes(presented)
    repeated = read_pillow_raster(presented, "image/png")
    assert isinstance(repeated, PillowRaster)
    assert repeated.samples == samples
    assert bytes(presented) == snapshot


def test_rgb_png_luma_equals_the_integer_bt601_formula() -> None:
    pixels = [(0, 0, 0), (255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255)]
    pixels += [(10, 20, 30), (200, 100, 50), (1, 2, 3), (99, 88, 77), (128, 128, 128)]
    array = np.array(pixels, dtype=np.uint8).reshape(2, 5, 3)
    image = Image.fromarray(array, "RGB")
    result = read_pillow_raster(_png(image), "image/png")
    assert isinstance(result, PillowRaster)
    expected = bytes(_luma(red, green, blue) for red, green, blue in pixels)
    assert result.samples == expected
    # The same weights as prw.lossless_tiff: a vectorized numpy check.
    flat = array.reshape(-1, 3).astype(np.uint32)
    weighted = flat[:, 0] * 19595 + flat[:, 1] * 38470 + flat[:, 2] * 7471 + 32768
    assert result.samples == (weighted >> 16).astype(np.uint8).tobytes()


def test_png_and_tiff_of_the_same_content_reduce_to_identical_samples() -> None:
    pixels = [(10, 20, 30), (200, 100, 50), (0, 0, 0), (255, 255, 255), (1, 2, 3)]
    pixels += [(99, 88, 77), (255, 0, 0), (0, 255, 0), (0, 0, 255), (128, 64, 32)]
    image = Image.fromarray(np.array(pixels, dtype=np.uint8).reshape(2, 5, 3), "RGB")
    from_png = read_pillow_raster(_png(image), "image/png")
    from_tiff = read_lossless_tiff(_tiff(image))
    assert isinstance(from_png, PillowRaster)
    assert not isinstance(from_tiff, RasterDecodeFailure)
    assert from_png.samples == from_tiff.samples

    gray = bytes(range(12))
    gray_image = Image.fromarray(np.frombuffer(gray, dtype=np.uint8).reshape(3, 4), "L")
    fixture = read_fixture_tiff(write_fixture_tiff(4, 3, gray))
    from_gray_png = read_pillow_raster(_png(gray_image), "image/png")
    assert not isinstance(fixture, RasterDecodeFailure)
    assert isinstance(from_gray_png, PillowRaster)
    assert from_gray_png.samples == fixture.samples == gray


def test_rgba_png_composites_transparency_onto_black() -> None:
    pixels = [
        (200, 100, 50, 128),
        (200, 100, 50, 0),
        (10, 20, 30, 255),
        (255, 255, 255, 1),
    ]
    image = Image.fromarray(np.array(pixels, dtype=np.uint8).reshape(2, 2, 4), "RGBA")
    result = read_pillow_raster(_png(image), "image/png")
    assert isinstance(result, PillowRaster)
    composited = [
        (_composite(200, 128), _composite(100, 128), _composite(50, 128)),
        (0, 0, 0),
        (10, 20, 30),
        (_composite(255, 1), _composite(255, 1), _composite(255, 1)),
    ]
    expected = bytes(_luma(*channels) for channels in composited)
    assert result.samples == expected
    # A fully transparent pixel is 0, the segmentation background, and an
    # opaque pixel keeps the plain luma of its color.
    assert result.samples[1] == 0
    assert result.samples[2] == _luma(10, 20, 30)


def test_la_and_palette_pngs_with_transparency() -> None:
    la_pixels = [(100, 255), (200, 128), (50, 0), (255, 255)]
    la_image = Image.fromarray(
        np.array(la_pixels, dtype=np.uint8).reshape(2, 2, 2), "LA"
    )
    la_result = read_pillow_raster(_png(la_image), "image/png")
    assert isinstance(la_result, PillowRaster)
    assert la_result.samples == bytes(
        _composite(luminance, alpha) for luminance, alpha in la_pixels
    )

    palette_image = Image.new("P", (3, 1))
    palette_image.putpalette([255, 0, 0, 0, 255, 0, 0, 0, 255] + [0, 0, 0] * 253)
    palette_image.putdata([0, 1, 2])
    payload = _png(palette_image, transparency=bytes([255, 128, 0]))
    palette_result = read_pillow_raster(payload, "image/png")
    assert isinstance(palette_result, PillowRaster)
    green = (_composite(0, 128), _composite(255, 128), _composite(0, 128))
    assert palette_result.samples == bytes([_luma(255, 0, 0), _luma(*green), 0])

    # An opaque palette composites to itself and reduces exactly like RGB.
    opaque_image = Image.new("P", (2, 1))
    opaque_image.putpalette([255, 0, 0, 0, 255, 0] + [0, 0, 0] * 254)
    opaque_image.putdata([0, 1])
    opaque_result = read_pillow_raster(_png(opaque_image), "image/png")
    assert isinstance(opaque_result, PillowRaster)
    assert opaque_result.samples == bytes([_luma(255, 0, 0), _luma(0, 255, 0)])


def test_one_bit_and_sixteen_bit_pngs() -> None:
    one_bit = Image.new("1", (4, 1))
    one_bit.putdata([1, 0, 1, 1])
    result = read_pillow_raster(_png(one_bit), "image/png")
    assert isinstance(result, PillowRaster)
    assert result.samples == bytes([255, 0, 255, 255])

    sixteen = Image.new("I;16", (2, 2))
    sixteen.putdata([0x1234, 0xABCD, 0x0102, 0xFF00])
    result = read_pillow_raster(_png(sixteen), "image/png")
    assert isinstance(result, PillowRaster)
    assert result.samples == bytes([0x12, 0xAB, 0x01, 0xFF])


def test_jpeg_decodes_with_correct_dimensions_and_approximate_luma() -> None:
    gray = Image.new("L", (5, 4), color=128)
    result = read_pillow_raster(_jpeg(gray), "image/jpeg")
    assert isinstance(result, PillowRaster)
    assert (result.width, result.height) == (5, 4)
    assert len(result.samples) == 20
    # JPEG is lossy: the luma is approximate, not exact bytes.
    assert all(abs(sample - 128) <= 2 for sample in result.samples)

    color = Image.new("RGB", (6, 3), color=(200, 100, 50))
    result = read_pillow_raster(_jpeg(color), "image/jpeg")
    assert isinstance(result, PillowRaster)
    assert (result.width, result.height) == (6, 3)
    expected = _luma(200, 100, 50)
    assert all(abs(sample - expected) <= 3 for sample in result.samples)


def test_corrupt_and_truncated_payloads_are_a_corrupt_failure() -> None:
    garbage = PNG_MAGIC + b"garbage-garbage-garbage"
    result = read_pillow_raster(garbage, "image/png")
    assert isinstance(result, RasterDecodeFailure)
    assert result.kind == "corrupt"

    full = _png(Image.new("RGB", (8, 8), color=(1, 2, 3)))
    truncated = read_pillow_raster(full[: len(full) // 2], "image/png")
    assert isinstance(truncated, RasterDecodeFailure)
    assert truncated.kind == "corrupt"

    # A valid header whose IDAT is cut mid-stream fails at load time.
    ihdr = struct.pack(">IIBBBBB", 4, 4, 8, 0, 0, 0, 0)
    raw = b"".join(b"\x00" + bytes([7] * 4) for _ in range(4))
    idat = zlib.compress(raw)
    cut_idat = (
        PNG_MAGIC
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat[: len(idat) // 2])
        + _chunk(b"IEND", b"")
    )
    result = read_pillow_raster(cut_idat, "image/png")
    assert isinstance(result, RasterDecodeFailure)
    assert result.kind == "corrupt"

    jpeg = _jpeg(Image.new("L", (8, 8), color=90))
    result = read_pillow_raster(jpeg[: len(jpeg) // 2], "image/jpeg")
    assert isinstance(result, RasterDecodeFailure)
    assert result.kind == "corrupt"


def test_an_oversized_ihdr_is_refused_without_decoding_pixels() -> None:
    # Each of these declares dimensions over a cap and carries no IDAT, so
    # a decoder that reached the pixel load would fail as corrupt instead.
    cases = {
        "bomb error": (100_000, 100_000),
        "bomb warning": (25_000, 20_000),
        "pixel cap": (20_000, 20_000),
        "side cap": (200_001, 5),
        "decoded byte cap": (16_000, 16_000),
    }
    for name, (width, height) in cases.items():
        result = read_pillow_raster(_png_with_ihdr(width, height), "image/png")
        assert isinstance(result, RasterDecodeFailure), name
        assert result.kind == "oversized", name

    # Control: the same header shape under every cap reaches the pixel load
    # and fails there, which proves the cases above never decoded pixels.
    control = read_pillow_raster(_png_with_ihdr(4, 4), "image/png")
    assert isinstance(control, RasterDecodeFailure)
    assert control.kind == "corrupt"


def test_magic_mismatch_and_caller_contract_errors() -> None:
    png = _png(Image.new("L", (2, 2)))
    jpeg = _jpeg(Image.new("L", (2, 2)))
    for payload, media_type in (
        (png, "image/jpeg"),
        (jpeg, "image/png"),
        (b"II*\x00" + b"\x00" * 8, "image/png"),
        (b"\x89PNG\r\n\x1a", "image/png"),
    ):
        result = read_pillow_raster(payload, media_type)
        assert isinstance(result, RasterDecodeFailure)
        assert result.kind == "not_png_or_jpeg"

    with pytest.raises(ValueError, match="image/png or image/jpeg"):
        read_pillow_raster(png, "image/tiff")
    with pytest.raises(TypeError, match="PNG or JPEG bytes"):
        read_pillow_raster("not-bytes", "image/png")  # type: ignore[arg-type]


def test_an_unsupported_mode_is_refused() -> None:
    cmyk = Image.new("CMYK", (4, 4), color=(0, 128, 128, 0))
    result = read_pillow_raster(_jpeg(cmyk), "image/jpeg")
    assert isinstance(result, RasterDecodeFailure)
    assert result.kind == "unsupported_mode"
    assert not hasattr(result, "samples")


def test_a_phys_or_dpi_chunk_does_not_change_the_samples() -> None:
    image = Image.new("L", (3, 3), color=77)
    low = _png(image, dpi=(72, 72))
    high = _png(image, dpi=(300, 300))
    assert low != high
    low_result = read_pillow_raster(low, "image/png")
    high_result = read_pillow_raster(high, "image/png")
    assert isinstance(low_result, PillowRaster)
    assert isinstance(high_result, PillowRaster)
    assert low_result.samples == high_result.samples == bytes([77] * 9)


def test_the_header_reader_reads_dimensions_and_mode_label_without_pixels() -> None:
    cases = [
        (Image.new("1", (4, 3)), "image/png", "Bilevel"),
        (Image.new("L", (4, 3)), "image/png", "Grayscale"),
        (Image.new("LA", (4, 3)), "image/png", "GrayscaleAlpha"),
        (Image.new("I;16", (4, 3)), "image/png", "Grayscale16"),
        (Image.new("P", (4, 3)), "image/png", "Palette"),
        (Image.new("RGB", (4, 3)), "image/png", "RGB"),
        (Image.new("RGBA", (4, 3)), "image/png", "RGBAlpha"),
        (Image.new("L", (4, 3)), "image/jpeg", "Grayscale"),
        (Image.new("RGB", (4, 3)), "image/jpeg", "RGB"),
    ]
    for image, media_type, label in cases:
        payload = _png(image) if media_type == "image/png" else _jpeg(image)
        header = read_pillow_header(payload, media_type)
        assert isinstance(header, PillowHeader), label
        assert (header.width, header.height) == (4, 3), label
        assert header.color_space == label, label

    # A header-only PNG has no pixel data: the header reader still answers,
    # while the raster reader fails at the pixel load.
    header_only = _png_with_ihdr(4, 4)
    header = read_pillow_header(header_only, "image/png")
    assert isinstance(header, PillowHeader)
    assert (header.width, header.height, header.color_space) == (4, 4, "Grayscale")
    raster = read_pillow_raster(header_only, "image/png")
    assert isinstance(raster, RasterDecodeFailure)
    assert raster.kind == "corrupt"

    oversized = read_pillow_header(_png_with_ihdr(200_001, 5), "image/png")
    assert isinstance(oversized, RasterDecodeFailure)
    assert oversized.kind == "oversized"


def test_result_and_failure_records_validate_their_fields() -> None:
    with pytest.raises(ValueError, match="decoder is pillow"):
        PillowRaster(
            width=1,
            height=1,
            samples=b"\x00",
            decoder_name="other",
            decoder_version=DECODER_VERSION,
        )
    with pytest.raises(ValueError, match="positive width and height"):
        PillowRaster(
            width=0,
            height=1,
            samples=b"",
            decoder_name=DECODER_NAME,
            decoder_version=DECODER_VERSION,
        )
    with pytest.raises(ValueError, match="one byte per pixel"):
        PillowRaster(
            width=2,
            height=2,
            samples=b"\x00",
            decoder_name=DECODER_NAME,
            decoder_version=DECODER_VERSION,
        )
    with pytest.raises(ValueError, match="not_png_or_jpeg"):
        RasterDecodeFailure(kind="other")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="mode label"):
        PillowHeader(width=1, height=1, color_space="Campfire")
    failure = RasterDecodeFailure(kind="oversized")
    assert not hasattr(failure, "outline")
    assert not hasattr(failure, "provenance")
