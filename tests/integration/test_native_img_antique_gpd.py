"""Integration tests for the pure-Python GPD/ANTIQUE image decoder."""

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
    """Encode raw bytes using Okumura LZSS literal-only chunks."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _make_gpd(
    width: int,
    height: int,
    bpp: int,
    pixel_data: bytes,
    *,
    signature: bytes = b"GPD ",
    colors: int = 0,
    palette_bgra: bytes = b"",
    packed_size: int | None = None,
) -> bytes:
    header = signature + struct.pack("<IIIii", 0, width, height, colors, bpp)
    if packed_size is None:
        packed_size = -1
    return header + palette_bgra + struct.pack("<i", packed_size) + pixel_data


def _assert_valid_png(png: bytes) -> None:
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png
    assert b"IDAT" in png
    assert b"IEND" in png


def test_registry_and_metadata_fields() -> None:
    dec = get_native_image_decoder("GPD/ANTIQUE")
    assert dec is not None
    assert dec.tag == "GPD/ANTIQUE"
    assert dec.extensions == ("gpd",)
    assert dec.aliases == ()


def test_probe_accepts_valid_and_rejects_invalid() -> None:
    dec = get_native_image_decoder("GPD/ANTIQUE")
    assert dec is not None

    valid_24 = _make_gpd(2, 2, 24, b"\x00" * 12)
    assert dec.probe(BinaryReader(valid_24)) is True
    assert probe_native_image(BinaryReader(valid_24)) is dec

    valid_8 = _make_gpd(2, 1, 8, b"\x00\x01", colors=2, palette_bgra=b"\x00" * 8)
    assert dec.probe(BinaryReader(valid_8)) is True

    # Invalid signature
    assert dec.probe(BinaryReader(_make_gpd(2, 2, 24, b"\x00" * 12, signature=b"gpd\x00"))) is False
    # Truncated header (< 0x18)
    assert dec.probe(BinaryReader(b"GPD \x00\x00\x00\x00")) is False
    # Zero dimensions
    assert dec.probe(BinaryReader(_make_gpd(0, 2, 24, b""))) is False
    assert dec.probe(BinaryReader(_make_gpd(2, 0, 24, b""))) is False
    # Unsupported bpp
    assert dec.probe(BinaryReader(_make_gpd(2, 2, 16, b""))) is False
    # Invalid 8-bit palette count
    assert dec.probe(BinaryReader(_make_gpd(2, 2, 8, b"", colors=0))) is False
    assert dec.probe(BinaryReader(_make_gpd(2, 2, 8, b"", colors=257))) is False


def test_decode_raw_24bpp_flipped_and_png() -> None:
    dec = get_native_image_decoder("GPD/ANTIQUE")
    assert dec is not None

    # Bottom-up BGR24:
    # row 0 (bottom, y=1): (10,20,30), (40,50,60)
    # row 1 (top,    y=0): (70,80,90), (100,110,120)
    bgr_bottom_up = bytes([10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120])
    expected_rgb_top_down = bytes([90, 80, 70, 120, 110, 100, 30, 20, 10, 60, 50, 40])
    data = _make_gpd(2, 2, 24, bgr_bottom_up, packed_size=-1)

    reader = BinaryReader(data)
    meta = dec.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "GPD/ANTIQUE"

    decoded = dec.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == expected_rgb_top_down
    _assert_valid_png(encode_png(decoded))


def test_decode_lzss_32bpp_opaque_flipped_and_png() -> None:
    dec = get_native_image_decoder("GPD/ANTIQUE")
    assert dec is not None

    # Bottom-up BGR32 (alpha byte ignored -> forced 0xFF):
    # row 0 (bottom, y=1): (1,2,3,0), (4,5,6,12)
    # row 1 (top,    y=0): (7,8,9,34), (10,11,12,56)
    raw = bytes(
        [
            1, 2, 3, 0,
            4, 5, 6, 12,
            7, 8, 9, 34,
            10, 11, 12, 56,
        ]
    )
    expected = bytes(
        [
            9, 8, 7, 255,
            12, 11, 10, 255,
            3, 2, 1, 255,
            6, 5, 4, 255,
        ]
    )
    compressed = _lzss_encode_literals(raw)
    data = _make_gpd(2, 2, 32, compressed, packed_size=len(compressed))

    decoded = dec.decode(BinaryReader(data))
    assert decoded.mode == "RGBA"
    assert decoded.pixels == expected
    _assert_valid_png(encode_png(decoded))


def test_decode_lzss_8bpp_indexed_with_backreference() -> None:
    dec = get_native_image_decoder("GPD/ANTIQUE")
    assert dec is not None

    # 3 colors in BGRX palette:
    # 0 -> RGB(255, 0, 0)   (BGRX: 0, 0, 255, 0)
    # 1 -> RGB(0, 255, 0)   (BGRX: 0, 255, 0, 0)
    # 2 -> RGB(0, 0, 255)   (BGRX: 255, 0, 0, 0)
    palette = bytes([0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 0])
    # 2x2 indexed bottom-up: row0 (bottom) = [0, 1], row1 (top) = [2, 2]
    # Encode [0, 1, 2] as literals, then repeat last byte? No, backreference min len=3.
    # For 4x1 indexed: [0, 1, 2, 0] -> literal 4 bytes + verify backreference with 3x2.
    # 3x2 indexed (6 bytes): bottom=[0,1,2], top=[0,1,2]
    # First 3 bytes literals (ctl=0x07), then backref offset=0xFEE, len=3 (lo=0xEE, hi=0xF0)
    compressed = bytes([0x07, 0, 1, 2, 0xEE, 0xF0])
    data = _make_gpd(
        3,
        2,
        8,
        compressed,
        colors=3,
        palette_bgra=palette,
        packed_size=len(compressed),
    )

    reader = BinaryReader(data)
    meta = dec.read_meta(reader)
    assert meta.width == 3
    assert meta.height == 2
    assert meta.bpp == 8
    assert meta.format == "GPD/ANTIQUE"

    decoded = dec.decode(reader)
    assert decoded.mode == "RGB"
    expected_row = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255])
    assert decoded.pixels == expected_row * 2
    _assert_valid_png(encode_png(decoded))


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"GPD \x00\x00\x00\x00",  # truncated header
        _make_gpd(2, 2, 24, b"\x00" * 12, signature=b"BAD!"),  # invalid sig
        _make_gpd(0, 4, 24, b""),  # zero width
        _make_gpd(4, 0, 24, b""),  # zero height
        _make_gpd(MAX_IMAGE_DIM + 1, 1, 24, b""),  # excessive width
        _make_gpd(1, MAX_IMAGE_DIM + 1, 24, b""),  # excessive height
        _make_gpd(2, 2, 16, b""),  # unsupported bpp
        _make_gpd(2, 2, 8, b"\x00" * 4, colors=0),  # zero colors for 8bpp
        _make_gpd(2, 2, 8, b"\x00" * 4, colors=257),  # too many colors for 8bpp
        _make_gpd(2, 2, 8, b"", colors=2, palette_bgra=b"\x00" * 4),  # truncated palette
        _make_gpd(2, 2, 24, b"\x00" * 4, packed_size=-1),  # truncated raw pixels
        _make_gpd(2, 2, 24, b"\x00" * 4, packed_size=-2),  # invalid negative packed_size
        _make_gpd(2, 2, 24, b"\x01\x02", packed_size=100),  # packed_size exceeds remaining
        _make_gpd(2, 2, 24, b"", packed_size=0),  # empty compressed stream
        _make_gpd(2, 2, 24, _lzss_encode_literals(b"\x00" * 5), packed_size=6),  # truncated LZSS
    ],
)
def test_corrupt_inputs_raise_corrupt_archive_error(payload: bytes) -> None:
    dec = get_native_image_decoder("GPD/ANTIQUE")
    assert dec is not None
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(payload))
