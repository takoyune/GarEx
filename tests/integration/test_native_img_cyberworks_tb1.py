"""Integration tests for the pure-Python Cyberworks/TinkerBell TB1 image decoder."""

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
from garex.errors import CorruptArchiveError


def _encode_tb1_literals(data: bytes) -> bytes:
    """Encode raw bytes as inverted-bit MSB-first LZSS literals only."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        # Control bit = 1 for literal (MSB-first), then bitwise-inverted.
        ctl = 0
        for j in range(len(chunk)):
            ctl |= 0x80 >> j
        out.append((~ctl) & 0xFF)
        for b in chunk:
            out.append((~b) & 0xFF)
    return bytes(out)


def _encode_tb1_with_backref(literals: bytes, offset: int, count: int) -> bytes:
    """Encode up to 7 literals followed by a single LZSS backreference (3..18 bytes)."""
    assert 0 <= len(literals) <= 7
    assert 3 <= count <= 18
    ctl = 0
    for j in range(len(literals)):
        ctl |= 0x80 >> j
    # Backref bit at position len(literals) stays 0.
    out = bytearray()
    out.append((~ctl) & 0xFF)
    for b in literals:
        out.append((~b) & 0xFF)
    word = ((offset & 0xFFF) << 4) | ((count - 3) & 0x0F)
    inv_word = (~word) & 0xFFFF
    out.extend(struct.pack("<H", inv_word))
    return bytes(out)


def _make_tb1(
    width: int,
    height: int,
    payload: bytes,
    *,
    signature: bytes = b"LEAF",
    subtype: bytes = b"64K",
    bpp: int = 24,
    gap: bytes = b"\x00" * 6,
) -> bytes:
    header = (
        signature
        + subtype
        + b"\x00" * 5  # 0x07..0x0B reserved
        + struct.pack("<HHH", width, height, bpp)  # 0x0C..0x11
        + gap  # 0x12..0x17
    )
    return header + payload


def test_registry_and_metadata_fields() -> None:
    dec = get_native_image_decoder("TB1")
    assert dec is not None
    assert dec.tag == "TB1"
    assert dec.extensions == ("tb1",)
    assert dec.aliases == ()


def test_probe_accepts_valid_and_rejects_invalid() -> None:
    dec = get_native_image_decoder("TB1")
    assert dec is not None

    valid = _make_tb1(2, 2, _encode_tb1_literals(b"\x11\x22\x33" * 4))
    assert dec.probe(BinaryReader(valid)) is True
    assert probe_native_image(BinaryReader(valid)) is dec

    # Invalid signature
    assert dec.probe(BinaryReader(_make_tb1(2, 2, b"", signature=b"BAD!"))) is False
    # Invalid subtype
    assert dec.probe(BinaryReader(_make_tb1(2, 2, b"", subtype=b"32K"))) is False
    # Unsupported bpp
    assert dec.probe(BinaryReader(_make_tb1(2, 2, b"", bpp=32))) is False
    # Truncated header
    assert dec.probe(BinaryReader(b"LEAF64K" + b"\x00" * 5)) is False
    # Zero dimensions
    assert dec.probe(BinaryReader(_make_tb1(0, 2, b""))) is False
    assert dec.probe(BinaryReader(_make_tb1(2, 0, b""))) is False
    # Excessive dimensions
    assert dec.probe(BinaryReader(_make_tb1(MAX_IMAGE_DIM + 1, 1, b""))) is False


def test_read_meta_and_decode_bgr24_bottom_up_and_png() -> None:
    dec = get_native_image_decoder("TB1")
    assert dec is not None

    # 2x2 BGR24 stored bottom-up: row 1 (bottom) first, row 0 (top) second
    bottom_up_bgr = bytes(
        [
            # bottom row (y=1): (70,80,90) -> RGB(90,80,70), (100,110,120) -> RGB(120,110,100)
            70, 80, 90,
            100, 110, 120,
            # top row (y=0): (10,20,30) -> RGB(30,20,10), (40,50,60) -> RGB(60,50,40)
            10, 20, 30,
            40, 50, 60,
        ]
    )
    expected_rgb = bytes(
        [
            # top row (y=0)
            30, 20, 10,
            60, 50, 40,
            # bottom row (y=1)
            90, 80, 70,
            120, 110, 100,
        ]
    )
    data = _make_tb1(2, 2, _encode_tb1_literals(bottom_up_bgr))
    reader = BinaryReader(data)

    meta = dec.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "TB1"

    decoded = dec.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == expected_rgb

    png = encode_png(decoded)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png
    assert b"IDAT" in png
    assert b"IEND" in png


def test_decode_with_lzss_backreference() -> None:
    dec = get_native_image_decoder("TB1")
    assert dec is not None

    # 2x1 image (6 bytes BGR): write 3 literal bytes (10, 20, 30) at ring pos 0xFEE,
    # then backref offset=0xFEE, count=3 to repeat (10, 20, 30).
    payload = _encode_tb1_with_backref(bytes([10, 20, 30]), offset=0xFEE, count=3)
    data = _make_tb1(2, 1, payload)

    decoded = dec.decode(BinaryReader(data))
    assert decoded.width == 2
    assert decoded.height == 1
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([30, 20, 10, 30, 20, 10])


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"LEAF64K" + b"\x00" * 10,  # truncated header (< 0x14)
        _make_tb1(2, 2, b"", gap=b"\x00" * 2),  # truncated before 0x18 pixel stream
        _make_tb1(2, 2, b"", signature=b"NOPE"),  # invalid signature
        _make_tb1(2, 2, b"", subtype=b"16K"),  # invalid subtype
        _make_tb1(2, 2, b"", bpp=16),  # unsupported bpp
        _make_tb1(0, 4, b""),  # zero width
        _make_tb1(4, 0, b""),  # zero height
        _make_tb1(MAX_IMAGE_DIM + 1, 1, b""),  # excessive width
        _make_tb1(1, MAX_IMAGE_DIM + 1, b""),  # excessive height
        _make_tb1(2, 2, _encode_tb1_literals(b"\x01\x02\x03")),  # truncated LZSS payload
        _make_tb1(2, 1, bytes([0xFF])),  # backref missing 2nd byte / truncated word
    ],
)
def test_corrupt_inputs_raise_corrupt_archive_error(payload: bytes) -> None:
    dec = get_native_image_decoder("TB1")
    assert dec is not None
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(payload))
