"""Integration tests for the native BasiL NG3 image decoder."""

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
from garex.backends.native.images.basil_ng3 import BasilNg3Decoder
from garex.errors import CorruptArchiveError

# BGR colors for palette / literal tests
_BGR_RED = bytes((0, 0, 255))       # RGB (255, 0, 0)
_BGR_GREEN = bytes((0, 255, 0))     # RGB (0, 255, 0)
_BGR_BLUE = bytes((255, 0, 0))      # RGB (0, 0, 255)
_BGR_YELLOW = bytes((0, 255, 255))  # RGB (255, 255, 0)
_BGR_CYAN = bytes((255, 255, 0))    # RGB (0, 255, 255)
_BGR_WHITE = bytes((255, 255, 255))


def _make_palette(entries: dict[int, bytes] | None = None) -> bytes:
    pal = bytearray(256 * 3)
    if entries:
        for idx, bgr in entries.items():
            assert len(bgr) == 3
            pal[idx * 3 : idx * 3 + 3] = bgr
    return bytes(pal)


def _make_ng3(
    width: int,
    height: int,
    payload: bytes = b"",
    *,
    palette: bytes | None = None,
    signature: bytes = b"NG3\x00",
) -> bytes:
    header = struct.pack("<4sII", signature, width, height)
    pal = _make_palette() if palette is None else palette
    return header + pal + payload


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("NG3")
    assert decoder is not None
    assert isinstance(decoder, BasilNg3Decoder)
    assert decoder.tag == "NG3"
    assert decoder.description == "BasiL image format"
    assert decoder.extensions == ("ng3",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = BasilNg3Decoder()
    valid = _make_ng3(1, 1, _BGR_RED)

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), BasilNg3Decoder)

    assert decoder.probe(BinaryReader(b"NG3\x00")) is False
    assert decoder.probe(BinaryReader(b"NG2\x00" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_decode_all_opcodes_and_encode_png() -> None:
    # 3x2 image stored bottom-up in BGR24:
    #   bottom row (emitted first):  Red (ctl=1, idx=10), Green x2 (ctl=2, idx=20, count=2)
    #   top row    (emitted second): count=0 no-op, literal Blue (B=255,G=0,R=0),
    #                                literal Yellow (B=0,G=255,R=255),
    #                                palette Cyan (ctl=1, idx=30)
    # Note: ctl bytes for literal Blue (255) and literal Yellow (0) are neither 1 nor 2.
    palette = _make_palette(
        {
            10: _BGR_RED,
            20: _BGR_GREEN,
            30: _BGR_CYAN,
        }
    )
    payload = bytes([
        # Bottom row: Red, Green, Green
        1, 10,
        2, 20, 2,
        # Zero-length run (no-op)
        2, 10, 0,
        # Top row: Blue (literal), Yellow (literal), Cyan (palette)
        255, 0, 0,
        0, 255, 255,
        1, 30,
    ])
    data = _make_ng3(3, 2, payload, palette=palette)

    decoder = BasilNg3Decoder()
    reader = BinaryReader(data, name="sample.ng3")

    meta = decoder.read_meta(reader)
    assert meta.width == 3
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "NG3"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 3
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        # Top row (flipped from second emitted row)
        0, 0, 255,      255, 255, 0,    0, 255, 255,
        # Bottom row (flipped from first emitted row)
        255, 0, 0,      0, 255, 0,      0, 255, 0,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (3, 2, 8, 2)


def test_clean_eof_leaves_trailing_pixels_zero() -> None:
    palette = _make_palette({5: _BGR_WHITE})
    # 2x1 image, only 1 pixel emitted before clean EOF
    data = _make_ng3(2, 1, bytes([1, 5]), palette=palette)

    decoder = BasilNg3Decoder()
    decoded = decoder.decode(BinaryReader(data, name="partial.ng3"))
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([255, 255, 255, 0, 0, 0])


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"NG3\x00\x01\x00",  # truncated header
        _make_ng3(1, 1, signature=b"BAD\x00"),  # invalid signature
        _make_ng3(0, 2),  # zero width
        _make_ng3(2, 0),  # zero height
        _make_ng3(MAX_IMAGE_DIM + 1, 1),  # exceeds MAX_IMAGE_DIM
    ],
)
def test_corrupt_header_raises(bad_data: bytes) -> None:
    decoder = BasilNg3Decoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.ng3"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.ng3"))


@pytest.mark.parametrize(
    "bad_data",
    [
        # Truncated palette
        struct.pack("<4sII", b"NG3\x00", 1, 1) + b"\x00" * 100,
        # Truncated ctl=1 operand (missing palette index)
        _make_ng3(1, 1, bytes([1])),
        # Truncated ctl=2 operands (missing index/count)
        _make_ng3(2, 1, bytes([2, 0])),
        # Truncated literal pixel (< 3 bytes)
        _make_ng3(1, 1, bytes([50, 60])),
        # RLE run overflows output buffer (3 pixels into 2x1 image)
        _make_ng3(2, 1, bytes([2, 0, 3])),
    ],
)
def test_corrupt_payload_raises(bad_data: bytes) -> None:
    decoder = BasilNg3Decoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad_payload.ng3"))
