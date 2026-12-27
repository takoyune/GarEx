"""Integration tests for the pure-Python CGD/CARRIERE image decoder."""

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


def _make_cgd(
    width: int,
    height: int,
    pixels_bgra: bytes | None = None,
    *,
    signature: bytes = b"cgd\x00",
    reserved: bytes = b"\x00" * 8,
) -> bytes:
    if pixels_bgra is None:
        pixels_bgra = b"\x11\x22\x33\x44" * (width * height)
    header = signature + reserved + struct.pack("<II", width, height)
    return header + pixels_bgra


def test_registry_and_metadata_fields() -> None:
    dec = get_native_image_decoder("CGD/CARRIERE")
    assert dec is not None
    assert dec.tag == "CGD/CARRIERE"
    assert dec.extensions == ("cgd",)
    assert dec.aliases == ()


def test_probe_accepts_valid_and_rejects_invalid() -> None:
    dec = get_native_image_decoder("CGD/CARRIERE")
    assert dec is not None

    valid = _make_cgd(2, 2)
    assert dec.probe(BinaryReader(valid)) is True
    assert probe_native_image(BinaryReader(valid)) is dec

    # Wrong signature
    assert dec.probe(BinaryReader(_make_cgd(2, 2, signature=b"CGD\x00"))) is False
    # Truncated header
    assert dec.probe(BinaryReader(b"cgd\x00\x00\x00")) is False
    # Zero dimensions
    assert dec.probe(BinaryReader(_make_cgd(0, 2, b""))) is False
    assert dec.probe(BinaryReader(_make_cgd(2, 0, b""))) is False


def test_read_meta_and_decode_exact_pixels_and_png() -> None:
    dec = get_native_image_decoder("CGD/CARRIERE")
    assert dec is not None

    # 2x2 BGRA32 pixels: (B, G, R, A)
    bgra = bytes(
        [
            10, 20, 30, 255,   # (0, 0) -> RGBA (30, 20, 10, 255)
            40, 50, 60, 128,   # (1, 0) -> RGBA (60, 50, 40, 128)
            70, 80, 90, 64,    # (0, 1) -> RGBA (90, 80, 70, 64)
            100, 110, 120, 0,  # (1, 1) -> RGBA (120, 110, 100, 0)
        ]
    )
    expected_rgba = bytes(
        [
            30, 20, 10, 255,
            60, 50, 40, 128,
            90, 80, 70, 64,
            120, 110, 100, 0,
        ]
    )
    data = _make_cgd(2, 2, bgra, reserved=b"\x01\x02\x03\x04\x05\x06\x07\x08")

    reader = BinaryReader(data)
    meta = dec.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "CGD/CARRIERE"

    decoded = dec.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGBA"
    assert decoded.pixels == expected_rgba

    png = encode_png(decoded)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png
    assert b"IDAT" in png
    assert b"IEND" in png


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"cgd\x00" + b"\x00" * 10,  # truncated header (< 0x14)
        _make_cgd(2, 2, signature=b"BAD!"),  # invalid signature
        _make_cgd(0, 4, b""),  # zero width
        _make_cgd(4, 0, b""),  # zero height
        _make_cgd(MAX_IMAGE_DIM + 1, 1, b""),  # excessive width
        _make_cgd(1, MAX_IMAGE_DIM + 1, b""),  # excessive height
        _make_cgd(2, 2, b"\x00" * 15),  # truncated pixel buffer (15 < 16)
    ],
)
def test_corrupt_inputs_raise_corrupt_archive_error(payload: bytes) -> None:
    dec = get_native_image_decoder("CGD/CARRIERE")
    assert dec is not None
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(payload))
