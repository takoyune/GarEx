"""Integration tests for the native Valkyria MAL image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.valkyria_mal import ValkyriaMalDecoder
from garex.errors import CorruptArchiveError


def _make_mal_header(width: int, height: int, *, reserved: int = 0) -> bytes:
    return struct.pack("<4s5sBHH", b"MICO", b"MSK00", reserved, width, height)


def _rle_fill(count: int, value: int) -> bytes:
    return struct.pack("<HB", count, value)


def _rle_literal(data: bytes) -> bytes:
    return struct.pack("<H", 0x8000 | len(data)) + data


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("MAL")
    assert decoder is not None
    assert isinstance(decoder, ValkyriaMalDecoder)
    assert decoder.tag == "MAL"
    assert decoder.extensions == ("mal",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = ValkyriaMalDecoder()
    valid = _make_mal_header(2, 2) + _rle_fill(4, 0x80)
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, ValkyriaMalDecoder)

    assert decoder.probe(BinaryReader(b"")) is False
    assert decoder.probe(BinaryReader(b"MICO MSK00")) is False
    assert decoder.probe(BinaryReader(b"MICO" + b"MSK01" + b"\x00" * 5)) is False
    assert decoder.probe(BinaryReader(b"BAD!" + b"MSK00" + b"\x00" * 5)) is False


def test_read_meta_and_decode_mixed_rle_and_literal() -> None:
    width, height = 4, 3
    payload = _rle_fill(4, 0x11) + _rle_literal(bytes([0x22, 0x33, 0x44, 0x55])) + _rle_fill(4, 0xFF)
    expected = bytes([0x11] * 4 + [0x22, 0x33, 0x44, 0x55] + [0xFF] * 4)
    data = _make_mal_header(width, height, reserved=0x7F) + payload

    decoder = ValkyriaMalDecoder()
    reader = BinaryReader(data, name="mask.mal")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 8
    assert meta.format == "MAL"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    assert decoded.pixels == expected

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


def test_decode_all_literal_and_all_fill() -> None:
    decoder = ValkyriaMalDecoder()

    fill_data = _make_mal_header(3, 2) + _rle_fill(6, 0xAB)
    decoded_fill = decoder.decode(BinaryReader(fill_data))
    assert decoded_fill.pixels == bytes([0xAB] * 6)

    lit_pixels = bytes([1, 2, 3, 4, 5, 6])
    lit_data = _make_mal_header(3, 2) + _rle_literal(lit_pixels)
    decoded_lit = decoder.decode(BinaryReader(lit_data))
    assert decoded_lit.pixels == lit_pixels


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"MICOMSK00\x00\x02\x00",  # truncated header
        struct.pack("<4s5sBHH", b"BAD!", b"MSK00", 0, 2, 2),  # bad signature
        struct.pack("<4s5sBHH", b"MICO", b"MSK99", 0, 2, 2),  # bad sub-signature
        _make_mal_header(0, 4),  # zero width
        _make_mal_header(4, 0),  # zero height
        _make_mal_header(20000, 1),  # exceeds MAX_IMAGE_DIM
        _make_mal_header(2, 2),  # missing payload
        _make_mal_header(2, 2) + struct.pack("<H", 0x0000),  # zero-length fill packet
        _make_mal_header(2, 2) + struct.pack("<H", 0x8000),  # zero-length literal packet
        _make_mal_header(2, 2) + _rle_fill(5, 0xFF),  # fill overflow
        _make_mal_header(2, 2) + _rle_literal(b"\x01\x02\x03\x04\x05"),  # literal overflow
        _make_mal_header(2, 2) + struct.pack("<H", 4),  # truncated fill value
        _make_mal_header(2, 2) + struct.pack("<H", 0x8004) + b"\x01\x02",  # truncated literal
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = ValkyriaMalDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.mal"))
