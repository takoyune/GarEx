"""Integration tests for the native Cmvs/Cvns MSK0 image decoder."""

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
from garex.backends.native.images.cmvs_msk0 import CmvsMsk0Decoder
from garex.errors import CorruptArchiveError


def _make_msk0(width: int, height: int, pixels: bytes, reserved: int = 0) -> bytes:
    header = struct.pack("<4sIII", b"MSK0", reserved, width, height)
    return header + pixels


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("MSK0")
    assert decoder is not None
    assert isinstance(decoder, CmvsMsk0Decoder)
    assert decoder.tag == "MSK0"
    assert decoder.extensions == ("msk",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = CmvsMsk0Decoder()
    valid = _make_msk0(2, 2, bytes([0, 64, 128, 255]))
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, CmvsMsk0Decoder)

    assert decoder.probe(BinaryReader(b"MSK0")) is False
    assert decoder.probe(BinaryReader(b"MSK1" + b"\x00" * 12)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_and_decode_pixels() -> None:
    width, height = 4, 3
    pixels = bytes(range(width * height))
    data = _make_msk0(width, height, pixels, reserved=0x12345678)

    decoder = CmvsMsk0Decoder()
    reader = BinaryReader(data, name="sample.msk")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 8
    assert meta.format == "MSK0"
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


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"MSK0\x00\x00\x00\x00\x01\x00\x00\x00",  # truncated header
        _make_msk0(1, 1, b"\x00").replace(b"MSK0", b"BAD!", 1),  # bad signature
        _make_msk0(0, 4, b""),  # zero width
        _make_msk0(4, 0, b""),  # zero height
        _make_msk0(MAX_IMAGE_DIM + 1, 1, b""),  # exceeds MAX_IMAGE_DIM
        _make_msk0(4, 4, b"\x00" * 15),  # truncated pixel buffer
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = CmvsMsk0Decoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.msk"))
