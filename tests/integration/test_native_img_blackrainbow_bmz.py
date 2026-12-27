"""Integration tests for the native BlackRainbow BMZ image decoder."""

from __future__ import annotations

import struct
import zlib

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.blackrainbow_bmz import BlackRainbowBmzDecoder
from garex.errors import CorruptArchiveError


def _make_bmp(
    width: int,
    height: int,
    bpp: int,
    pixel_rows: bytes,
    *,
    palette: bytes = b"",
    top_down: bool = False,
    compression: int = 0,
    extra_header: bytes = b"",
) -> bytes:
    """Build a minimal valid Windows BITMAPINFOHEADER BMP byte buffer."""
    dib_size = 40
    pixel_offset = 14 + dib_size + len(extra_header) + len(palette)
    file_size = pixel_offset + len(pixel_rows)
    file_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, pixel_offset)
    signed_h = -height if top_down else height
    colors_used = (len(palette) // 4) if palette else 0
    info_header = struct.pack(
        "<IiiHHIIiiII",
        dib_size,
        width,
        signed_h,
        1,
        bpp,
        compression,
        len(pixel_rows),
        0,
        0,
        colors_used,
        0,
    )
    return file_header + info_header + extra_header + palette + pixel_rows


def _wrap_bmz(bmp: bytes, *, declared_size: int | None = None, signature: bytes = b"ZLC3") -> bytes:
    size = len(bmp) if declared_size is None else declared_size
    header = struct.pack("<4sI", signature, size)
    return header + zlib.compress(bmp, level=9)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("BMZ")
    assert decoder is not None
    assert isinstance(decoder, BlackRainbowBmzDecoder)
    assert decoder.tag == "BMZ"
    assert decoder.extensions == ("bmz",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = BlackRainbowBmzDecoder()
    bmp = _make_bmp(1, 1, 24, b"\x00\x00\xFF\x00")
    valid = _wrap_bmz(bmp)

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), BlackRainbowBmzDecoder)

    assert decoder.probe(BinaryReader(b"ZLC3")) is False
    assert decoder.probe(BinaryReader(b"ZLC2" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_decode_24bpp_bottom_up_and_encode_png() -> None:
    # 2x2 image, stride = ((2*24+31)//32)*4 = 8 bytes (2 bytes padding per row)
    # Bottom row (y=1): blue (0,0,255), green (0,255,0) -> BGR
    # Top row (y=0): red (255,0,0), white (255,255,255) -> BGR
    row_bottom = b"\xFF\x00\x00" + b"\x00\xFF\x00" + b"\x00\x00"
    row_top = b"\x00\x00\xFF" + b"\xFF\xFF\xFF" + b"\x00\x00"
    bmp = _make_bmp(2, 2, 24, row_bottom + row_top, top_down=False)
    data = _wrap_bmz(bmp)

    decoder = BlackRainbowBmzDecoder()
    reader = BinaryReader(data, name="sample24.bmz")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "BMZ"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,    255, 255, 255,
        0, 0, 255,    0, 255, 0,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 2)


def test_decode_32bpp_top_down_with_alpha() -> None:
    # Top-down 2x1 BGRA pixels
    pixels_bgra = bytes([
        0, 0, 255, 128,     # red, alpha=128
        255, 0, 0, 255,     # blue, alpha=255
    ])
    bmp = _make_bmp(2, 1, 32, pixels_bgra, top_down=True)
    data = _wrap_bmz(bmp)

    decoder = BlackRainbowBmzDecoder()
    decoded = decoder.decode(BinaryReader(data, name="alpha.bmz"))
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([
        255, 0, 0, 128,
        0, 0, 255, 255,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    color_type = png_bytes[25]
    assert color_type == 6  # RGBA


def test_decode_32bpp_bgrx_all_zero_alpha_forced_opaque() -> None:
    pixels_bgrx = bytes([10, 20, 30, 0])
    bmp = _make_bmp(1, 1, 32, pixels_bgrx, top_down=True)
    data = _wrap_bmz(bmp)

    decoder = BlackRainbowBmzDecoder()
    decoded = decoder.decode(BinaryReader(data, name="bgrx.bmz"))
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([30, 20, 10, 255])


def test_decode_8bpp_paletted_bottom_up() -> None:
    palette = bytes([
        0, 0, 255, 0,   # idx 0: red (BGRA)
        255, 0, 0, 0,   # idx 1: blue (BGRA)
    ])
    # 2x2 image, stride = 4 bytes
    row_bottom = bytes([1, 0, 0, 0])
    row_top = bytes([0, 1, 0, 0])
    bmp = _make_bmp(2, 2, 8, row_bottom + row_top, palette=palette)
    data = _wrap_bmz(bmp)

    decoder = BlackRainbowBmzDecoder()
    reader = BinaryReader(data, name="pal8.bmz")
    meta = decoder.read_meta(reader)
    assert meta.bpp == 8
    decoded = decoder.decode(reader)
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,  0, 0, 255,
        0, 0, 255,  255, 0, 0,
    ])


def test_decode_16bpp_rgb565() -> None:
    # Red in RGB565: 0xF800, Green: 0x07E0; row padded to 4 bytes (already 4)
    masks = struct.pack("<III", 0xF800, 0x07E0, 0x001F)
    pixels = struct.pack("<HH", 0xF800, 0x07E0)
    bmp = _make_bmp(2, 1, 16, pixels, top_down=True, compression=3, extra_header=masks)
    data = _wrap_bmz(bmp)

    decoder = BlackRainbowBmzDecoder()
    decoded = decoder.decode(BinaryReader(data, name="rgb565.bmz"))
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([255, 0, 0, 0, 255, 0])


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"ZLC3\x00\x00",  # truncated header
        _wrap_bmz(_make_bmp(1, 1, 24, b"\x00\x00\x00\x00"), signature=b"BAD!"),  # invalid signature
        b"ZLC3" + struct.pack("<I", 10) + zlib.compress(b"x" * 10),  # declared size < min BMP
        b"ZLC3" + struct.pack("<I", 100) + b"not-valid-zlib",  # corrupt zlib stream
        _wrap_bmz(_make_bmp(1, 1, 24, b"\x00\x00\x00\x00"), declared_size=200),  # header size mismatch
        _wrap_bmz(b"XX" + b"\x00" * 52),  # invalid embedded BMP magic
        _wrap_bmz(_make_bmp(0, 2, 24, b"")),  # zero width
        _wrap_bmz(_make_bmp(2, 0, 24, b"")),  # zero height
        _wrap_bmz(_make_bmp(MAX_IMAGE_DIM + 1, 1, 24, b"")),  # exceeds MAX_IMAGE_DIM
        _wrap_bmz(_make_bmp(2, 2, 24, b"\x00" * 4)),  # truncated BMP pixel data
        _wrap_bmz(_make_bmp(1, 1, 12, b"\x00" * 4)),  # unsupported bpp
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = BlackRainbowBmzDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.bmz"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.bmz"))
