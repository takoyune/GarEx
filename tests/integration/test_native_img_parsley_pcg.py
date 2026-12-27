"""Integration tests for the native Software House Parsley PCG image decoder."""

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
from garex.backends.native.images.parsley_pcg import ParsleyPcgDecoder
from garex.errors import CorruptArchiveError


def _make_pcg(width: int, height: int, bgra_pixels: bytes, reserved: bytes = b"\x00" * 8) -> bytes:
    header = b"PCG0" + reserved + struct.pack("<II", width, height)
    return header + bgra_pixels


def _verify_png(png_bytes: bytes, expected_width: int, expected_height: int) -> None:
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    pos = 8
    chunks: dict[bytes, bytes] = {}
    while pos < len(png_bytes):
        length = struct.unpack_from(">I", png_bytes, pos)[0]
        chunk_type = png_bytes[pos + 4 : pos + 8]
        data = png_bytes[pos + 8 : pos + 8 + length]
        crc = struct.unpack_from(">I", png_bytes, pos + 8 + length)[0]
        expected_crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        assert crc == expected_crc
        chunks[chunk_type] = data
        pos += 12 + length
    assert pos == len(png_bytes)
    assert b"IHDR" in chunks and b"IDAT" in chunks and b"IEND" in chunks
    w, h, bit_depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", chunks[b"IHDR"])
    assert (w, h, bit_depth, color_type, comp, filt, interlace) == (
        expected_width,
        expected_height,
        8,
        6,  # RGBA
        0,
        0,
        0,
    )


def test_registry_and_metadata() -> None:
    dec = get_native_image_decoder("PCG")
    assert isinstance(dec, ParsleyPcgDecoder)
    assert dec.tag == "PCG"
    assert dec.extensions == ("pcg",)
    assert dec.aliases == ()


def test_probe_valid_and_invalid() -> None:
    dec = ParsleyPcgDecoder()
    # Valid 2x2 BGRA image
    data = _make_pcg(2, 2, bytes([1, 2, 3, 255] * 4))
    assert dec.probe(BinaryReader(data)) is True
    assert isinstance(probe_native_image(BinaryReader(data)), ParsleyPcgDecoder)

    # Wrong signature
    bad_sig = b"PCG1" + b"\x00" * 8 + struct.pack("<II", 2, 2) + bytes(16)
    assert dec.probe(BinaryReader(bad_sig)) is False

    # Too short
    assert dec.probe(BinaryReader(b"PCG0" + b"\x00" * 8)) is False

    # Length mismatch (truncated)
    assert dec.probe(BinaryReader(data[:-4])) is False

    # Length mismatch (trailing byte)
    assert dec.probe(BinaryReader(data + b"\x00")) is False

    # Zero dimension
    assert dec.probe(BinaryReader(_make_pcg(0, 2, b""))) is False


def test_read_meta_corrupt_cases() -> None:
    dec = ParsleyPcgDecoder()

    # Too short header
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(b"PCG0\x00\x00"))

    # Invalid signature
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(b"BAD!" + b"\x00" * 8 + struct.pack("<II", 1, 1) + b"\x00" * 4))

    # Zero dimensions
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_make_pcg(0, 4, b"")))
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_make_pcg(4, 0, b"")))

    # Dimension over MAX_IMAGE_DIM
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_make_pcg(MAX_IMAGE_DIM + 1, 1, b"")))

    # Truncated pixel data
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_make_pcg(2, 2, b"\x00" * 12)))

    # Trailing extra bytes
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_make_pcg(2, 2, b"\x00" * 17)))


def test_decode_and_encode_png_roundtrip() -> None:
    # 2x2 image in BGRA order:
    # (0,0) = Red   (B=0,   G=0,   R=255, A=255)
    # (1,0) = Green (B=0,   G=255, R=0,   A=128)
    # (0,1) = Blue  (B=255, G=0,   R=0,   A=64)
    # (1,1) = Gray  (B=10,  G=20,  R=30,  A=0)
    bgra = bytes(
        [
            0, 0, 255, 255,
            0, 255, 0, 128,
            255, 0, 0, 64,
            10, 20, 30, 0,
        ]
    )
    expected_rgba = bytes(
        [
            255, 0, 0, 255,
            0, 255, 0, 128,
            0, 0, 255, 64,
            30, 20, 10, 0,
        ]
    )
    raw = _make_pcg(2, 2, bgra, reserved=b"\x01\x02\x03\x04\x05\x06\x07\x08")
    dec = ParsleyPcgDecoder()
    reader = BinaryReader(raw)

    meta = dec.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "PCG"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    img = dec.decode(reader)
    assert img.width == 2
    assert img.height == 2
    assert img.mode == "RGBA"
    assert img.pixels == expected_rgba

    png = encode_png(img)
    _verify_png(png, 2, 2)
