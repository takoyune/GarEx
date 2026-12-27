"""Integration tests for the pure-Python GPD/ANKH image decoder."""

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


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode raw bytes using Okumura LZSS literal-only chunks (flags = 0xFF)."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _make_gpd(
    width: int,
    height: int,
    compressed_payload: bytes,
    *,
    signature: bytes = b"gpd\x00",
    header_size: int = 16,
) -> bytes:
    if header_size == 16:
        header = signature + struct.pack("<IIi", width, height, 0)
        return header + compressed_payload
    if header_size == 12:
        header = signature + struct.pack("<II", width, height)
        # Ensure offset 0x0C is non-zero so the decoder selects header_size=12.
        assert len(compressed_payload) >= 4
        assert struct.unpack_from("<i", compressed_payload, 0)[0] != 0
        return header + compressed_payload
    raise ValueError(f"Unsupported test header_size: {header_size}")


def test_registry_and_metadata_fields() -> None:
    dec = get_native_image_decoder("GPD/ANKH")
    assert dec is not None
    assert dec.tag == "GPD/ANKH"
    assert dec.extensions == ("gpd",)
    assert dec.aliases == ()


def test_probe_accepts_valid_and_rejects_invalid() -> None:
    dec = get_native_image_decoder("GPD/ANKH")
    assert dec is not None

    payload = _lzss_encode_literals(b"\x11\x22\x33" * 4)
    valid = _make_gpd(2, 2, payload)
    assert dec.probe(BinaryReader(valid)) is True
    assert probe_native_image(BinaryReader(valid)) is dec

    # Wrong signature
    assert dec.probe(BinaryReader(_make_gpd(2, 2, payload, signature=b"GPD\x00"))) is False
    # Truncated header
    assert dec.probe(BinaryReader(b"gpd\x00\x02\x00\x00\x00")) is False
    # Zero dimensions
    assert dec.probe(BinaryReader(_make_gpd(0, 2, payload))) is False
    assert dec.probe(BinaryReader(_make_gpd(2, 0, payload))) is False


def test_read_meta_and_decode_header16_flipped_bgr24_and_png() -> None:
    dec = get_native_image_decoder("GPD/ANKH")
    assert dec is not None

    # 2x2 BGR24 bottom-up:
    # row 0 in file is bottom row (y=1): (10,20,30), (40,50,60)
    # row 1 in file is top row    (y=0): (70,80,90), (100,110,120)
    bgr_bottom_up = bytes(
        [
            10, 20, 30,
            40, 50, 60,
            70, 80, 90,
            100, 110, 120,
        ]
    )
    expected_rgb_top_down = bytes(
        [
            90, 80, 70,
            120, 110, 100,
            30, 20, 10,
            60, 50, 40,
        ]
    )
    data = _make_gpd(2, 2, _lzss_encode_literals(bgr_bottom_up), header_size=16)

    reader = BinaryReader(data)
    meta = dec.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "GPD/ANKH"

    decoded = dec.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == expected_rgb_top_down

    png = encode_png(decoded)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png
    assert b"IDAT" in png
    assert b"IEND" in png


def test_decode_header12_when_offset_0x0c_nonzero() -> None:
    dec = get_native_image_decoder("GPD/ANKH")
    assert dec is not None

    # 2x2 BGR24 bottom-up with literal-only LZSS payload.
    # First control byte is 0xFF (non-zero), so int32 at offset 0x0C is non-zero.
    bgr_bottom_up = bytes(
        [
            1, 2, 3,
            4, 5, 6,
            7, 8, 9,
            10, 11, 12,
        ]
    )
    expected_rgb_top_down = bytes(
        [
            9, 8, 7,
            12, 11, 10,
            3, 2, 1,
            6, 5, 4,
        ]
    )
    data = _make_gpd(2, 2, _lzss_encode_literals(bgr_bottom_up), header_size=12)

    reader = BinaryReader(data)
    meta = dec.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "GPD/ANKH"

    decoded = dec.decode(reader)
    assert decoded.mode == "RGB"
    assert decoded.pixels == expected_rgb_top_down


def test_decode_with_lzss_backreference() -> None:
    dec = get_native_image_decoder("GPD/ANKH")
    assert dec is not None

    # 3x1 BGR24: 3 identical pixels (10, 20, 30) -> 9 bytes.
    # First 3 bytes literals (ctl bits 0,1,2 = 1), next 6 bytes backreference to frame[0xFEE], len=6.
    # offset = 0xFEE => lo = 0xEE, hi_offset = 0xF0; count = 6 => hi_len = 3 => hi = 0xF3.
    payload = bytes([0x07, 10, 20, 30, 0xEE, 0xF3])
    data = _make_gpd(3, 1, payload, header_size=16)

    decoded = dec.decode(BinaryReader(data))
    assert decoded.width == 3
    assert decoded.height == 1
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([30, 20, 10] * 3)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"gpd\x00" + b"\x00" * 8,  # truncated header (< 0x10)
        _make_gpd(2, 2, _lzss_encode_literals(b"\x00" * 12), signature=b"BAD!"),  # invalid sig
        _make_gpd(0, 4, b"\x01\x00"),  # zero width
        _make_gpd(4, 0, b"\x01\x00"),  # zero height
        _make_gpd(MAX_IMAGE_DIM + 1, 1, b"\x01\x00"),  # excessive width
        _make_gpd(1, MAX_IMAGE_DIM + 1, b"\x01\x00"),  # excessive height
        _make_gpd(2, 2, b""),  # empty compressed stream
        _make_gpd(2, 2, _lzss_encode_literals(b"\x00" * 5)),  # truncated decompressed pixels
    ],
)
def test_corrupt_inputs_raise_corrupt_archive_error(payload: bytes) -> None:
    dec = get_native_image_decoder("GPD/ANKH")
    assert dec is not None
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(payload))
