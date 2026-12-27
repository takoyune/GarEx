"""Integration tests for the native elf Ai5 engine RMT image decoder."""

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
from garex.backends.native.images.elf_rmt import ElfRmtDecoder
from garex.errors import CorruptArchiveError


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode raw bytes using Okumura LZSS literal-only packets (ctl = 0xFF)."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        ctl = (1 << len(chunk)) - 1
        out.append(ctl)
        out.extend(chunk)
    return bytes(out)


def _delta_encode(bottom_up_bgra: bytes, width: int, height: int) -> bytes:
    """Apply the forward delta transform inverse of RmtFormat.Read."""
    stride = width * 4
    expected = stride * height
    assert len(bottom_up_bgra) == expected
    out = bytearray(expected)
    # Row 0: pixel x stores diff from pixel x-1
    out[:4] = bottom_up_bgra[:4]
    for i in range(4, stride):
        out[i] = (bottom_up_bgra[i] - bottom_up_bgra[i - 4]) & 0xFF
    # Rows 1..H-1: pixel stores diff from pixel directly above in buffer order
    for i in range(stride, expected):
        out[i] = (bottom_up_bgra[i] - bottom_up_bgra[i - stride]) & 0xFF
    return bytes(out)


def _make_rmt(
    width: int,
    height: int,
    bottom_up_bgra: bytes,
    *,
    offset_x: int = 0,
    offset_y: int = 0,
    signature: bytes = b"RMT ",
    raw_payload: bytes | None = None,
) -> bytes:
    header = struct.pack("<4siiII", signature, offset_x, offset_y, width, height)
    if raw_payload is not None:
        return header + raw_payload
    delta = _delta_encode(bottom_up_bgra, width, height)
    return header + _lzss_encode_literals(delta)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("RMT")
    assert decoder is not None
    assert isinstance(decoder, ElfRmtDecoder)
    assert decoder.tag == "RMT"
    assert decoder.extensions == ("rmt",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = ElfRmtDecoder()
    valid = _make_rmt(1, 1, bytes([0, 0, 255, 255]))

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), ElfRmtDecoder)

    assert decoder.probe(BinaryReader(b"RMT ")) is False
    assert decoder.probe(BinaryReader(b"RMT\x00" + b"\x00" * 20)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_and_decode_with_offsets_and_png() -> None:
    # 2x2 image stored bottom-up in BGRA:
    # Buffer row 0 (bottom, y=1): Blue (255, 0, 0, 255), Green (0, 255, 0, 128)
    # Buffer row 1 (top, y=0):    Red  (0, 0, 255, 200), White (255, 255, 255, 64)
    bottom_up_bgra = bytes([
        255, 0, 0, 255,     0, 255, 0, 128,
        0, 0, 255, 200,     255, 255, 255, 64,
    ])
    data = _make_rmt(2, 2, bottom_up_bgra, offset_x=-12, offset_y=34)

    decoder = ElfRmtDecoder()
    reader = BinaryReader(data, name="sprite.rmt")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "RMT"
    assert meta.offset_x == -12
    assert meta.offset_y == 34

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGBA"
    assert decoded.offset_x == -12
    assert decoded.offset_y == 34
    # Expected top-down RGBA:
    # Row 0 (top):    Red (255, 0, 0, 200), White (255, 255, 255, 64)
    # Row 1 (bottom): Blue (0, 0, 255, 255), Green (0, 255, 0, 128)
    assert decoded.pixels == bytes([
        255, 0, 0, 200,     255, 255, 255, 64,
        0, 0, 255, 255,     0, 255, 0, 128,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 6)


def test_decode_lzss_backreference_and_wraparound() -> None:
    # 3x2 uniform red-ish pixels with alpha to exercise modulo-256 wraparound
    # and LZSS back-reference decoding (delta bytes after pixel 0 are all 0x00).
    bottom_up_bgra = bytes([10, 200, 250, 180]) * 6
    delta = _delta_encode(bottom_up_bgra, 3, 2)
    # First 4 bytes as literals, remaining 20 bytes as back-reference to zeros at ring pos 0
    # (frame is zero-initialized): count = 3 + 0x0F = 18, followed by 3 more zeros = 21 >= 20.
    payload = bytes([0x0F]) + delta[:4] + bytes([0x00, 0x0F, 0x00, 0x00])
    data = struct.pack("<4siiII", b"RMT ", 0, 0, 3, 2) + payload

    decoder = ElfRmtDecoder()
    decoded = decoder.decode(BinaryReader(data, name="backref.rmt"))
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([250, 200, 10, 180]) * 6


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"RMT \x00\x00\x00\x00",  # truncated header
        struct.pack("<4siiII", b"BAD!", 0, 0, 2, 2) + b"\x01\x00",  # invalid signature
        struct.pack("<4siiII", b"RMT ", 0, 0, 0, 2) + b"\x01\x00",  # zero width
        struct.pack("<4siiII", b"RMT ", 0, 0, 2, 0) + b"\x01\x00",  # zero height
        struct.pack("<4siiII", b"RMT ", 0, 0, MAX_IMAGE_DIM + 1, 1) + b"\x01\x00",  # oversized dim
    ],
)
def test_corrupt_header_raises(bad_data: bytes) -> None:
    decoder = ElfRmtDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.rmt"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.rmt"))


@pytest.mark.parametrize(
    "bad_data",
    [
        struct.pack("<4siiII", b"RMT ", 0, 0, 2, 2),  # missing payload
        struct.pack("<4siiII", b"RMT ", 0, 0, 2, 2) + b"\xFF\x01\x02",  # truncated LZSS payload
    ],
)
def test_corrupt_payload_raises(bad_data: bytes) -> None:
    decoder = ElfRmtDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad_payload.rmt"))
