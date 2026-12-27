"""Integration tests for the native Ankh MSK/ANKH image decoder."""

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
from garex.backends.native.images.ankh_msk import AnkhMskDecoder
from garex.errors import CorruptArchiveError


def _lzss_encode_literals(raw: bytes) -> bytes:
    """Encode raw bytes using Okumura 1989 LZSS literal-only control blocks."""
    out = bytearray()
    for i in range(0, len(raw), 8):
        chunk = raw[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _make_msk(
    width: int,
    height: int,
    compressed_payload: bytes,
    *,
    short_header: bool = False,
) -> bytes:
    if short_header:
        return struct.pack("<4sII", b"msk\x00", width, height) + compressed_payload
    return struct.pack("<4sIII", b"msk\x00", width, height, 0) + compressed_payload


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("MSK/ANKH")
    assert decoder is not None
    assert isinstance(decoder, AnkhMskDecoder)
    assert decoder.tag == "MSK/ANKH"
    assert decoder.extensions == ("msk",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = AnkhMskDecoder()
    valid = _make_msk(2, 2, _lzss_encode_literals(bytes([0, 64, 128, 255])))
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, AnkhMskDecoder)

    assert decoder.probe(BinaryReader(b"msk\x00")) is False
    assert decoder.probe(BinaryReader(b"MSK0" + b"\x00" * 12)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_and_decode_16_byte_header_flipped() -> None:
    width, height = 4, 3
    top_down_rows = [
        bytes([10, 20, 30, 40]),
        bytes([50, 60, 70, 80]),
        bytes([90, 100, 110, 120]),
    ]
    bottom_up_pixels = b"".join(reversed(top_down_rows))
    expected_top_down = b"".join(top_down_rows)

    data = _make_msk(
        width,
        height,
        _lzss_encode_literals(bottom_up_pixels),
        short_header=False,
    )

    decoder = AnkhMskDecoder()
    reader = BinaryReader(data, name="sample16.msk")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 8
    assert meta.format == "MSK/ANKH"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    assert decoded.pixels == expected_top_down

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert png_w == width
    assert png_h == height
    assert bit_depth == 8
    assert color_type == 0  # Grayscale


def test_decode_12_byte_header_with_lzss_backref() -> None:
    """Verify short 12-byte header (bytes 12..15 != 0) and LZSS back-reference."""
    width, height = 4, 2
    # Emit 4 literals (0x11, 0x22, 0x33, 0x44) at frame pos 0xFEE..0xFF1,
    # then a back-reference of offset=0xFEE, count=4 (encoded hi=(0xF<<4)|(4-3)=0xF1, lo=0xEE).
    payload = bytes([0x0F, 0x11, 0x22, 0x33, 0x44, 0xEE, 0xF1])
    # First 4 bytes of payload are non-zero (0x0F, 0x11, 0x22, 0x33), so HeaderSize = 12.
    data = _make_msk(width, height, payload, short_header=True)
    assert struct.unpack_from("<i", data, 12)[0] != 0

    decoder = AnkhMskDecoder()
    decoded = decoder.decode(BinaryReader(data, name="sample12.msk"))
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    # Both rows are identical, so flipped output matches raw order.
    assert decoded.pixels == bytes([0x11, 0x22, 0x33, 0x44] * 2)


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"msk\x00\x01\x00\x00\x00\x01\x00\x00\x00",  # truncated header (< 16 bytes)
        _make_msk(1, 1, _lzss_encode_literals(b"\x00")).replace(b"msk\x00", b"BAD!", 1),
        _make_msk(0, 4, b"\x00"),  # zero width
        _make_msk(4, 0, b"\x00"),  # zero height
        _make_msk(MAX_IMAGE_DIM + 1, 1, b"\x00"),  # exceeds MAX_IMAGE_DIM
        struct.pack("<4sIII", b"msk\x00", 2, 2, 0),  # missing payload after 16-byte header
        _make_msk(4, 4, _lzss_encode_literals(b"\x00" * 10)),  # truncated LZSS output
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = AnkhMskDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.msk"))
