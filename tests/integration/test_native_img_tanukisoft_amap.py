"""Integration tests for the native TanukiSoft AMAP (.af) image decoder."""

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
from garex.backends.native.images.tanukisoft_amap import TanukiSoftAmapDecoder
from garex.errors import CorruptArchiveError


def _lzss_encode_literals(raw: bytes) -> bytes:
    """Encode raw bytes as literal-only AMAP LZSS control blocks."""
    out = bytearray()
    for i in range(0, len(raw), 8):
        chunk = raw[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _make_amap(
    width: int,
    height: int,
    compressed_payload: bytes,
    *,
    unpacked_size: int | None = None,
) -> bytes:
    size = width * height if unpacked_size is None else unpacked_size
    header = struct.pack("<4sHH8si", b"AMAP", width, height, b"\x00" * 8, size)
    return header + compressed_payload


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("AMAP")
    assert decoder is not None
    assert isinstance(decoder, TanukiSoftAmapDecoder)
    assert decoder.tag == "AMAP"
    assert decoder.extensions == ("af",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = TanukiSoftAmapDecoder()
    valid = _make_amap(2, 2, _lzss_encode_literals(bytes([0, 64, 128, 255])))
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, TanukiSoftAmapDecoder)

    assert decoder.probe(BinaryReader(b"AMAP")) is False
    assert decoder.probe(BinaryReader(b"BMP\x00" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_decode_literals_and_encode_png() -> None:
    width, height = 4, 3
    pixels = bytes([i * 20 for i in range(width * height)])
    data = _make_amap(width, height, _lzss_encode_literals(pixels))

    decoder = TanukiSoftAmapDecoder()
    reader = BinaryReader(data, name="sample.af")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 8
    assert meta.format == "AMAP"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    assert decoded.pixels == pixels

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


def test_decode_with_inverted_length_backref() -> None:
    """Verify AMAP LZSS back-reference uses inverted length nibble (~hi & 0xF)."""
    width, height = 4, 2
    # Emit 4 literals (0x10, 0x20, 0x30, 0x40) at frame positions 0xFEE..0xFF1.
    # Back-reference to offset=0xFEE with count=4:
    #   count = 3 + (~hi & 0x0F) = 4  =>  (~hi & 0x0F) = 1  =>  (hi & 0x0F) = 0x0E
    #   offset = 0xFEE  =>  lo = 0xEE, hi_nibble = 0xF0  =>  hi = 0xFE
    payload = bytes([0x0F, 0x10, 0x20, 0x30, 0x40, 0xEE, 0xFE])
    data = _make_amap(width, height, payload)

    decoder = TanukiSoftAmapDecoder()
    decoded = decoder.decode(BinaryReader(data, name="backref.af"))
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    assert decoded.pixels == bytes([0x10, 0x20, 0x30, 0x40] * 2)


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"AMAP\x02\x00\x02\x00" + b"\x00" * 8,  # truncated header (< 20 bytes)
        _make_amap(1, 1, _lzss_encode_literals(b"\x00")).replace(b"AMAP", b"BAD!", 1),
        _make_amap(0, 4, b"\x00", unpacked_size=0),  # zero width
        _make_amap(4, 0, b"\x00", unpacked_size=0),  # zero height
        _make_amap(MAX_IMAGE_DIM + 1, 1, b"\x00", unpacked_size=MAX_IMAGE_DIM + 1),
        _make_amap(4, 4, _lzss_encode_literals(b"\x00" * 16), unpacked_size=-1),
        _make_amap(4, 4, _lzss_encode_literals(b"\x00" * 16), unpacked_size=8),  # < w*h
        struct.pack("<4sHH8si", b"AMAP", 2, 2, b"\x00" * 8, 4),  # missing payload
        _make_amap(4, 4, _lzss_encode_literals(b"\x00" * 10)),  # truncated LZSS output
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = TanukiSoftAmapDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.af"))
