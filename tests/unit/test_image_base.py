"""Unit tests for the pure-Python native image decoder base & PNG encoder."""

from __future__ import annotations

import struct
import zlib

import pytest

from garex.backends.native.image_base import (
    DecodedImage,
    apply_palette_indexed,
    bgr555_to_rgb,
    bgr565_to_rgb,
    bgr_to_rgb,
    bgra_to_rgba,
    encode_png,
    flip_rows,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError


def test_encode_png_rgba_and_roundtrip() -> None:
    pixels = bytes([
        255, 0, 0, 255,   0, 255, 0, 128,
        0, 0, 255, 255,   255, 255, 255, 0,
    ])
    png = encode_png(DecodedImage(width=2, height=2, mode="RGBA", pixels=pixels))
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    # Parse IHDR
    ihdr_len = struct.unpack(">I", png[8:12])[0]
    assert ihdr_len == 13
    assert png[12:16] == b"IHDR"
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (2, 2, 8, 6)
    # Parse IDAT
    idat_len = struct.unpack(">I", png[33:37])[0]
    assert png[37:41] == b"IDAT"
    raw = zlib.decompress(png[41 : 41 + idat_len])
    assert raw == b"\x00" + pixels[:8] + b"\x00" + pixels[8:]


def test_pixel_helpers() -> None:
    assert bgra_to_rgba(b"\x01\x02\x03\x04") == b"\x03\x02\x01\x04"
    assert bgra_to_rgba(b"\x01\x02\x03\x04", force_opaque=True) == b"\x03\x02\x01\xff"
    assert bgr_to_rgb(b"\x01\x02\x03") == b"\x03\x02\x01"
    assert bgr555_to_rgb(struct.pack("<H", 0x7C00)) == bytes([255, 0, 0])
    assert bgr565_to_rgb(struct.pack("<H", 0x07E0)) == bytes([0, 255, 0])
    assert flip_rows(b"\x01\x02\x03\x04", 2, 2, 1) == b"\x03\x04\x01\x02"
    pal = bytes([10, 20, 30, 255, 40, 50, 60, 128])
    assert apply_palette_indexed(bytes([0, 1]), pal, width=2, height=1, has_alpha=True) == bytes(
        [30, 20, 10, 255, 60, 50, 40, 128]
    )


def test_dimension_validation() -> None:
    with pytest.raises(CorruptArchiveError):
        validate_image_dimensions(0, 10)
    with pytest.raises(CorruptArchiveError):
        validate_image_dimensions(20000, 10)
    with pytest.raises(CorruptArchiveError):
        validate_image_dimensions(10000, 10000)
