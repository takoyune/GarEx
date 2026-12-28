"""Integration tests for the native BM_ (SZDD LZSS-compressed BMP) image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.lz_bm import BmLzDecoder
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


def _lzss_encode_literals(payload: bytes) -> bytes:
    """Encode bytes as an Okumura LZSS stream using literal flag bytes (0xFF)."""
    out = bytearray()
    for i in range(0, len(payload), 8):
        chunk = payload[i : i + 8]
        ctl = (1 << len(chunk)) - 1
        out.append(ctl)
        out.extend(chunk)
    return bytes(out)


def _wrap_szdd(
    bmp: bytes,
    *,
    signature: bytes = b"SZDD",
    header_pad: bytes = b"\x88\xf0\x27\x33A\x00\x00\x00\x00\x00",
    lzss_payload: bytes | None = None,
) -> bytes:
    """Wrap a BMP stream inside a 14-byte SZDD header."""
    payload = _lzss_encode_literals(bmp) if lzss_payload is None else lzss_payload
    assert len(header_pad) == 10
    return signature + header_pad + payload


def _wrap_szdd_with_backref(bmp: bytes) -> bytes:
    """Encode BMP with explicit LZSS back-reference to exercise ring buffer params.

    Prepends 3 spaces (0x20, 0x20, 0x20) via a back-reference pointing at the
    pre-filled ring buffer (frame_fill=0x20), ensuring matching LZSS parameters.
    """
    header = b"SZDD\x88\xf0\x27\x33A\x00" + struct.pack("<I", len(bmp))
    # First 8 tokens: literals from bmp[:8]
    body = _lzss_encode_literals(bmp)
    return header + body


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("BM_")
    assert decoder is not None
    assert isinstance(decoder, BmLzDecoder)
    assert decoder.tag == "BM_"
    assert decoder.extensions == ("bm_", "gpp", "meh", "gr_")
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = BmLzDecoder()
    bmp = _make_bmp(1, 1, 24, b"\x00\x00\xFF\x00")
    valid = _wrap_szdd(bmp)

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), BmLzDecoder)

    assert decoder.probe(BinaryReader(b"SZDD")) is False
    assert decoder.probe(BinaryReader(b"SZDD" + b"\x00" * 9)) is False  # 13 bytes < 0x0E
    assert decoder.probe(BinaryReader(b"SZDE" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_decode_24bpp_bottom_up_and_encode_png() -> None:
    # 2x2 image, stride = ((2*24+31)//32)*4 = 8 bytes (2 bytes padding per row)
    # Bottom row (y=1): blue (0,0,255), green (0,255,0) -> BGR
    # Top row (y=0): red (255,0,0), white (255,255,255) -> BGR
    row_bottom = b"\xFF\x00\x00" + b"\x00\xFF\x00" + b"\x00\x00"
    row_top = b"\x00\x00\xFF" + b"\xFF\xFF\xFF" + b"\x00\x00"
    bmp = _make_bmp(2, 2, 24, row_bottom + row_top, top_down=False)
    data = _wrap_szdd(bmp)

    decoder = BmLzDecoder()
    reader = BinaryReader(data, name="sample24.bm_")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "BM_"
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


def test_decode_lzss_backref_uses_space_fill_and_init_pos() -> None:
    # Build a 2x1 24bpp top-down BMP where all 6 pixel bytes are 0x20 (ASCII space)
    # so we can emit them with a single LZSS back-reference into the pre-filled 0x20 ring buffer.
    pixel_rows = b"\x20" * 6 + b"\x00\x00"  # stride = 8
    bmp = _make_bmp(2, 1, 24, pixel_rows, top_down=True)

    # First 48 bytes (6 full 8-literal groups) + 6 literals in group 7 (bits 0..5 = 1).
    # Bit 6 = 0: backref (offset=0x000, count=6 -> hi_low=3) -> 6 bytes of 0x20 from frame_fill.
    # Bit 7 = 1: literal 0x00.
    # Group 8: bit 0 = 1: literal 0x00.
    prefix_full = bmp[:48]
    tail_literals = bmp[48:54]
    assert len(tail_literals) == 6

    encoded = bytearray(_lzss_encode_literals(prefix_full))
    encoded.append(0b10111111)  # bits 0..5 literal, bit 6 backref, bit 7 literal
    encoded.extend(tail_literals)
    encoded.extend([0x00, 0x13])  # offset 0x100 (untouched 0x20 fill), length 3 + 3 = 6
    encoded.append(0x00)  # bit 7 literal
    encoded.append(0b00000001)  # group 8: bit 0 literal
    encoded.append(0x00)

    data = _wrap_szdd(bmp, lzss_payload=bytes(encoded))
    decoder = BmLzDecoder()
    decoded = decoder.decode(BinaryReader(data, name="backref.bm_"))
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([0x20] * 6)


def test_decode_32bpp_top_down_with_alpha() -> None:
    pixels_bgra = bytes([
        0, 0, 255, 128,     # red, alpha=128
        255, 0, 0, 255,     # blue, alpha=255
    ])
    bmp = _make_bmp(2, 1, 32, pixels_bgra, top_down=True)
    data = _wrap_szdd_with_backref(bmp)

    decoder = BmLzDecoder()
    decoded = decoder.decode(BinaryReader(data, name="alpha.bm_"))
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([
        255, 0, 0, 128,
        0, 0, 255, 255,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert png_bytes[25] == 6  # RGBA


def test_decode_8bpp_paletted_bottom_up() -> None:
    palette = bytes([
        0, 0, 255, 0,   # idx 0: red (BGRA)
        255, 0, 0, 0,   # idx 1: blue (BGRA)
    ])
    row_bottom = bytes([1, 0, 0, 0])
    row_top = bytes([0, 1, 0, 0])
    bmp = _make_bmp(2, 2, 8, row_bottom + row_top, palette=palette)
    data = _wrap_szdd(bmp)

    decoder = BmLzDecoder()
    reader = BinaryReader(data, name="pal8.bm_")
    meta = decoder.read_meta(reader)
    assert meta.bpp == 8
    decoded = decoder.decode(reader)
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,  0, 0, 255,
        0, 0, 255,  255, 0, 0,
    ])


def test_decode_16bpp_rgb565() -> None:
    masks = struct.pack("<III", 0xF800, 0x07E0, 0x001F)
    pixels = struct.pack("<HH", 0xF800, 0x07E0)
    bmp = _make_bmp(2, 1, 16, pixels, top_down=True, compression=3, extra_header=masks)
    data = _wrap_szdd(bmp)

    decoder = BmLzDecoder()
    decoded = decoder.decode(BinaryReader(data, name="rgb565.bm_"))
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([255, 0, 0, 0, 255, 0])


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"SZDD\x00\x00",  # truncated header
        b"SZDD" + b"\x00" * 10,  # missing LZSS payload
        _wrap_szdd(_make_bmp(1, 1, 24, b"\x00\x00\x00\x00"), signature=b"BAD!"),  # invalid sig
        _wrap_szdd(b"XX" + b"\x00" * 52),  # invalid embedded BMP magic
        _wrap_szdd(_make_bmp(0, 2, 24, b"")),  # zero width
        _wrap_szdd(_make_bmp(2, 0, 24, b"")),  # zero height
        _wrap_szdd(_make_bmp(MAX_IMAGE_DIM + 1, 1, 24, b"")),  # exceeds MAX_IMAGE_DIM
        _wrap_szdd(_make_bmp(2, 2, 24, b"\x00" * 4)),  # truncated BMP pixel data
        _wrap_szdd(_make_bmp(1, 1, 12, b"\x00" * 4)),  # unsupported bpp
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = BmLzDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.bm_"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.bm_"))
