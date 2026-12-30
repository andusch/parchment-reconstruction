"""Decode one PNG or JPEG into 8-bit grayscale samples with Pillow.

This module is the decoder for the non-TIFF masters that ``prw.ingest``
accepts. It uses Pillow to parse the container and numpy for the
per-pixel integer math. It does not rewrite the presented bytes.

``DECODER_NAME`` is ``pillow`` and ``DECODER_VERSION`` is the installed
``PIL.__version__``. The TIFF masters keep their own decoders:
``synthetic_uncompressed_tiff`` version ``1`` from ``prw.fixture_tiff``
and ``lossless_tiff`` version ``1`` from ``prw.lossless_tiff``.

Accepted input, when ``media_type`` is ``image/png`` or ``image/jpeg``
and the payload magic matches it (the 8-byte PNG signature, or the
3-byte JPEG ``FF D8 FF`` marker):

- Pillow modes ``L``, ``LA``, ``RGB``, ``RGBA``, ``P``, ``1``, and
  ``I;16``. Any other mode, including CMYK and YCbCr JPEG, is refused.
- At most ``_MAX_EDGE`` pixels on a side, ``_MAX_PIXELS`` pixels, and
  ``_MAX_DECODED_BYTES`` decoded bytes, a cap that covers the RGBA
  intermediate at width*height*4. The caps are checked from
  ``Image.open`` before any pixel load or convert, and
  ``Image.MAX_IMAGE_PIXELS`` is set to the pixel cap so Pillow's own
  ``DecompressionBombError`` and ``DecompressionBombWarning`` name the
  same limit.

Resolution metadata is never read into anything. ``image.info`` is not
consulted for DPI, PPI, EXIF, an ICC profile, or orientation: no EXIF
orientation is applied, and no header resolution becomes
``pixels_per_mm``. Two files that differ only in a pHYs or DPI chunk
decode to identical samples.

The samples handed to the outline algorithm are 8-bit, row-major, and
BlackIsZero: 0 is black and 255 is white. The mode mapping is:

- ``L`` maps directly (identity).
- ``1`` expands to 0 or 255.
- ``I;16`` keeps the high byte, matching ``prw.lossless_tiff``.
- ``LA`` composites the luminance channel onto black with its alpha.
- ``RGB`` reduces with the integer BT.601 weights ``(19595, 38470,
  7471)``, a rounding bias of 32768, and a shift right of 16. These are
  the same weights as ``prw.lossless_tiff``, so a PNG and a TIFF of the
  same visual content reduce to identical samples.
- ``RGBA`` composites each color channel onto black first, then applies
  the same BT.601 reduction to the composited RGB.
- ``P`` converts through RGBA, so a palette entry's transparency becomes
  alpha. An opaque palette composites to itself and reduces exactly
  like RGB.

Alpha is composited onto black per channel: ``out = (channel * alpha +
127) // 255``. A fully transparent pixel becomes 0, the background for
segmentation. That reduction is part of this decoder. It is not a color
measurement, not a reading, and not a calibration.

Refused, as ``RasterDecodeFailure`` and not an outline:

- ``not_png_or_jpeg``: the payload magic does not match ``media_type``.
- ``oversized``: a dimension, pixel count, or decoded-byte count above
  the caps, including Pillow's decompression-bomb signals.
- ``corrupt``: truncated or corrupt bytes, ``UnidentifiedImageError``,
  and ``OSError`` from Pillow.
- ``unsupported_mode``: a Pillow mode outside the mapping above.

A decode failure has no polygon, no outline, no hypothesis, and no
epistemic class. ``read_pillow_header`` reads the width, height, and
color-space label from the same checked header without loading pixels.
"""

from __future__ import annotations

import io
import warnings
from dataclasses import dataclass
from typing import Literal

import numpy as np
import PIL
from PIL import Image, UnidentifiedImageError

DECODER_NAME = "pillow"
DECODER_VERSION = PIL.__version__

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"

_MAX_EDGE = 200_000
_MAX_PIXELS = 400_000_000
# Decoded-byte cap: the RGBA intermediate is width*height*4 bytes, and
# the pixel cap alone would leave that intermediate above this bound.
_MAX_DECODED_BYTES = 1_000_000_000

_LUMA_RED = 19595
_LUMA_GREEN = 38470
_LUMA_BLUE = 7471
_LUMA_BIAS = 32768
_ALPHA_BIAS = 127
_ALPHA_DIVISOR = 255

# Pillow raises DecompressionBombError above twice this value and warns
# above it. The value is this decoder's own pixel cap, so both signals
# are converted into the same ``oversized`` failure below.
Image.MAX_IMAGE_PIXELS = _MAX_PIXELS

RasterDecodeFailureKind = Literal[
    "not_png_or_jpeg",
    "oversized",
    "corrupt",
    "unsupported_mode",
]

_PNG_MEDIA_TYPE = "image/png"
_JPEG_MEDIA_TYPE = "image/jpeg"
_ACCEPTED_MEDIA_TYPES = (_PNG_MEDIA_TYPE, _JPEG_MEDIA_TYPE)

_SUPPORTED_MODES = frozenset({"1", "L", "LA", "RGB", "RGBA", "P", "I;16"})

# Truthful color_space labels for a source_image row, keyed by the
# decoded Pillow mode. They describe the stored mode; they are not a
# color measurement and not a calibration.
_MODE_COLOR_SPACE = {
    "1": "Bilevel",
    "L": "Grayscale",
    "LA": "GrayscaleAlpha",
    "I;16": "Grayscale16",
    "P": "Palette",
    "RGB": "RGB",
    "RGBA": "RGBAlpha",
}

# Pillow signals corrupt or truncated input with these exception types.
# They are converted into the structured ``corrupt`` failure so that no
# raw PIL exception escapes the decoder.
_CORRUPT_EXCEPTIONS = (UnidentifiedImageError, OSError, ValueError, SyntaxError)


@dataclass(frozen=True, slots=True)
class PillowRaster:
    """Width, height, and row-major 8-bit BlackIsZero samples.

    ``decoder_name`` and ``decoder_version`` are ``pillow`` and the
    installed ``PIL.__version__``. There is no ``pixels_per_mm`` field.
    """

    width: int
    height: int
    samples: bytes
    decoder_name: str
    decoder_version: str

    def __post_init__(self) -> None:
        if self.decoder_name != DECODER_NAME or self.decoder_version != DECODER_VERSION:
            raise ValueError("The decoder is pillow with the installed PIL version.")
        if self.width < 1 or self.height < 1:
            raise ValueError("A decoded image has a positive width and height.")
        if len(self.samples) != self.width * self.height:
            raise ValueError("Grayscale samples are one byte per pixel.")


@dataclass(frozen=True, slots=True)
class PillowHeader:
    """Width, height, and color space label from a PNG or JPEG header.

    No pixel data is decoded. ``color_space`` is the label mapped from
    the Pillow mode. It is not a color measurement and not a calibration.
    """

    width: int
    height: int
    color_space: str

    def __post_init__(self) -> None:
        if self.width < 1 or self.height < 1:
            raise ValueError("A decoded image has a positive width and height.")
        if self.color_space not in _MODE_COLOR_SPACE.values():
            raise ValueError("A Pillow header color space is a mode label.")


@dataclass(frozen=True, slots=True)
class RasterDecodeFailure:
    """A PNG or JPEG that this decoder will not turn into samples.

    Not an outline, not a hypothesis, and not an epistemic class. No
    polygon is produced. The presented bytes are not modified.
    """

    kind: RasterDecodeFailureKind

    def __post_init__(self) -> None:
        if self.kind not in {
            "not_png_or_jpeg",
            "oversized",
            "corrupt",
            "unsupported_mode",
        }:
            raise ValueError(
                "A raster decode failure is not_png_or_jpeg, oversized, "
                "corrupt, or unsupported_mode."
            )


def read_pillow_raster(
    payload: bytes | bytearray, media_type: str
) -> PillowRaster | RasterDecodeFailure:
    """Return grayscale samples, or a decode failure.

    ``payload`` is not modified. The result has no outline and no
    ``pixels_per_mm`` field.
    """
    if not isinstance(payload, bytes | bytearray):
        raise TypeError("The Pillow raster decoder takes PNG or JPEG bytes.")
    if media_type not in _ACCEPTED_MEDIA_TYPES:
        raise ValueError("media_type is image/png or image/jpeg.")
    data = bytes(payload)
    opened = _open_checked(data, media_type)
    if isinstance(opened, RasterDecodeFailure):
        return opened
    image = opened
    width, height = image.size
    try:
        try:
            image.load()
            samples = _grayscale_samples(image)
        except _CORRUPT_EXCEPTIONS:
            return RasterDecodeFailure(kind="corrupt")
    finally:
        image.close()
    return PillowRaster(
        width=width,
        height=height,
        samples=samples,
        decoder_name=DECODER_NAME,
        decoder_version=DECODER_VERSION,
    )


def read_pillow_header(
    payload: bytes | bytearray, media_type: str
) -> PillowHeader | RasterDecodeFailure:
    """Read width, height, and the mode label without decoding pixels.

    ``payload`` is not modified. The same magic, size, and mode caps as
    ``read_pillow_raster`` apply, and pixel data is not loaded.
    """
    if not isinstance(payload, bytes | bytearray):
        raise TypeError("The Pillow header reader takes PNG or JPEG bytes.")
    if media_type not in _ACCEPTED_MEDIA_TYPES:
        raise ValueError("media_type is image/png or image/jpeg.")
    data = bytes(payload)
    opened = _open_checked(data, media_type)
    if isinstance(opened, RasterDecodeFailure):
        return opened
    image = opened
    try:
        width, height = image.size
        color_space = _MODE_COLOR_SPACE[image.mode]
    finally:
        image.close()
    return PillowHeader(width=width, height=height, color_space=color_space)


def _open_checked(data: bytes, media_type: str) -> Image.Image | RasterDecodeFailure:
    """Open ``data`` and enforce the magic, size, and mode caps.

    The returned image is open and the caller closes it. Pixel data is
    not loaded here: the size caps are checked from the header alone,
    before any load or convert.
    """
    magic = PNG_MAGIC if media_type == _PNG_MEDIA_TYPE else JPEG_MAGIC
    if not data.startswith(magic):
        return RasterDecodeFailure(kind="not_png_or_jpeg")
    try:
        with warnings.catch_warnings():
            # A decompression-bomb warning is this decoder's oversized
            # signal, so it is raised as an error and converted below.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data))
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return RasterDecodeFailure(kind="oversized")
    except _CORRUPT_EXCEPTIONS:
        return RasterDecodeFailure(kind="corrupt")
    width, height = image.size
    if (
        width > _MAX_EDGE
        or height > _MAX_EDGE
        or width * height > _MAX_PIXELS
        or width * height * 4 > _MAX_DECODED_BYTES
    ):
        image.close()
        return RasterDecodeFailure(kind="oversized")
    if image.mode not in _SUPPORTED_MODES:
        image.close()
        return RasterDecodeFailure(kind="unsupported_mode")
    return image


def _composite(channel: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Composite one channel onto black: ``(channel * alpha + 127) // 255``."""
    product = channel.astype(np.uint32) * alpha.astype(np.uint32) + _ALPHA_BIAS
    return (product // _ALPHA_DIVISOR).astype(np.uint8)


def _luma(red: np.ndarray, green: np.ndarray, blue: np.ndarray) -> np.ndarray:
    """Integer BT.601 luma, the same weights as ``prw.lossless_tiff``."""
    weighted = (
        red.astype(np.uint32) * _LUMA_RED
        + green.astype(np.uint32) * _LUMA_GREEN
        + blue.astype(np.uint32) * _LUMA_BLUE
        + _LUMA_BIAS
    )
    return (weighted >> 16).astype(np.uint8)


def _grayscale_samples(image: Image.Image) -> bytes:
    """Reduce a loaded, mode-checked image to row-major grayscale bytes.

    ``_open_checked`` has already refused every mode outside the
    documented mapping, so the final branch is an internal invariant.
    """
    mode = image.mode
    if mode == "P":
        # The palette and any transparency become RGBA. An opaque palette
        # composites to itself, so this reduces exactly like RGB.
        image = image.convert("RGBA")
        mode = image.mode
    if mode == "1":
        image = image.convert("L")
        mode = image.mode
    array = np.asarray(image)
    if mode == "L":
        return array.tobytes()
    if mode == "I;16":
        high = (array.astype(np.uint32) >> 8).astype(np.uint8)
        return high.tobytes()
    if mode == "LA":
        return _composite(array[..., 0], array[..., 1]).tobytes()
    if mode == "RGB":
        return _luma(array[..., 0], array[..., 1], array[..., 2]).tobytes()
    if mode == "RGBA":
        alpha = array[..., 3]
        red = _composite(array[..., 0], alpha)
        green = _composite(array[..., 1], alpha)
        blue = _composite(array[..., 2], alpha)
        return _luma(red, green, blue).tobytes()
    raise RuntimeError(f"The mode {mode} was not refused by the header check.")
