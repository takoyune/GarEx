"""Integration tests for the pure-Python CsWare B5 image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    bgr555_to_rgb,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.errors import CorruptArchiveError


def _make_b5_header(
    width: int,
    height: int,
    *,
    signature: bytes = b"b5w\x00",
) -> bytes:
    return signature + struct.pack("<HH", width, height)


def _encode_b5_literal(bgr555: int) -> bytes:
    """Encode a single 15-bit BGR555 pixel as a B5 literal token (bit 15 = 1)."""
    return struct.pack("<H", 0x8000 | (bgr555 & 0x7FFF))


def _encode_b5_copy(offset_index: int, count: int) -> bytes:
    """Encode a B5 backreference token (bit 15 = 0)."""
    assert 0 <= offset_index < 128
    assert 0 <= count <= 0xFF
    return struct.pack("<H", (offset_index << 8) | count)


def _pack_bgr555(r5: int, g5: int, b5: int) -> int:
    return ((r5 & 0x1F) << 10) | ((g5 & 0x1F) << 5) | (b5 & 0x1F)


def test_registry_and_metadata_fields() -> None:
    dec = get_native_image_decoder("B5")
    assert dec is not None
    assert dec.tag == "B5"
    assert dec.extensions == ("b5",)
    assert dec.aliases == ()


def test_probe_accepts_valid_and_rejects_invalid() -> None:
    dec = get_native_image_decoder("B5")
    assert dec is not None

    valid = _make_b5_header(2, 2) + _encode_b5_literal(0) * 4
    assert dec.probe(BinaryReader(valid)) is True
    assert probe_native_image(BinaryReader(valid)) is dec

    # Invalid signature
    assert dec.probe(BinaryReader(_make_b5_header(2, 2, signature=b"BAD!"))) is False
    assert dec.probe(BinaryReader(_make_b5_header(2, 2, signature=b"b5x\x00"))) is False
    # Truncated header
    assert dec.probe(BinaryReader(b"b5w\x00\x02\x00")) is False
    # Zero dimensions
    assert dec.probe(BinaryReader(_make_b5_header(0, 2))) is False
    assert dec.probe(BinaryReader(_make_b5_header(2, 0))) is False
    # Excessive dimensions
    assert dec.probe(BinaryReader(_make_b5_header(MAX_IMAGE_DIM + 1, 1))) is False


def test_read_meta_decode_literals_and_backrefs_and_encode_png() -> None:
    dec = get_native_image_decoder("B5")
    assert dec is not None

    # 4x2 image:
    # Row 0: p0 (red), p1 (green), copy(-1, 1) -> green, copy(-3, 1) -> red
    # Row 1: copy(offset=-width, 4) -> copies entire row 0
    # Offset table index 0..7 are -1..-8; index 8 is -width + 6, ..., index 14 is -width + 0.
    p_red = _pack_bgr555(31, 0, 0)
    p_green = _pack_bgr555(0, 31, 0)

    payload = b"".join(
        [
            # Row 0
            _encode_b5_literal(p_red),
            _encode_b5_literal(p_green),
            _encode_b5_copy(0, 1),  # offset -1 -> p_green
            _encode_b5_copy(2, 1),  # offset -3 -> p_red
            # Row 1: index 14 -> -width + 0 = -4
            _encode_b5_copy(14, 4),
        ]
    )
    data = _make_b5_header(4, 2) + payload
    reader = BinaryReader(data)

    meta = dec.read_meta(reader)
    assert meta.width == 4
    assert meta.height == 2
    assert meta.bpp == 16
    assert meta.format == "B5"

    decoded = dec.decode(reader)
    assert decoded.width == 4
    assert decoded.height == 2
    assert decoded.mode == "RGB"

    expected_bgr555 = struct.pack(
        "<8H",
        p_red,
        p_green,
        p_green,
        p_red,
        p_red,
        p_green,
        p_green,
        p_red,
    )
    assert decoded.pixels == bgr555_to_rgb(expected_bgr555)

    png = encode_png(decoded)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png
    assert b"IDAT" in png
    assert b"IEND" in png


def test_decode_overlapping_run_copy() -> None:
    dec = get_native_image_decoder("B5")
    assert dec is not None

    # 4x1 image: 1 literal pixel followed by copy(offset=-1, count=3)
    p_blue = _pack_bgr555(0, 0, 31)
    data = _make_b5_header(4, 1) + _encode_b5_literal(p_blue) + _encode_b5_copy(0, 3)

    decoded = dec.decode(BinaryReader(data))
    expected_bgr555 = struct.pack("<4H", p_blue, p_blue, p_blue, p_blue)
    assert decoded.pixels == bgr555_to_rgb(expected_bgr555)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"b5w\x00\x02\x00",  # truncated header (< 8)
        _make_b5_header(2, 2, signature=b"NOPE"),  # invalid signature
        _make_b5_header(2, 2, signature=b"b5x\x00"),  # wrong signature byte
        _make_b5_header(0, 4),  # zero width
        _make_b5_header(4, 0),  # zero height
        _make_b5_header(MAX_IMAGE_DIM + 1, 1),  # excessive width
        _make_b5_header(1, MAX_IMAGE_DIM + 1),  # excessive height
        _make_b5_header(2, 1) + _encode_b5_literal(0),  # truncated stream
        _make_b5_header(2, 1) + _encode_b5_copy(0, 0),  # zero-length copy (infinite loop guard)
        _make_b5_header(2, 1) + _encode_b5_copy(0, 1),  # underflow before pixel 0
        _make_b5_header(2, 1) + _encode_b5_literal(0) + _encode_b5_copy(0, 2),  # copy overflows row width
        _make_b5_header(2, 1) + _encode_b5_literal(0) + _encode_b5_copy(8, 1),  # forward ref on narrow width (src = -2 + 6 = +4)
    ],
)
def test_corrupt_inputs_raise_corrupt_archive_error(payload: bytes) -> None:
    dec = get_native_image_decoder("B5")
    assert dec is not None
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(payload))
