"""Integration tests for the native KScript KSL (KSLM) image decoder."""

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
from garex.backends.native.images.kscript_ksl import KScriptKslDecoder
from garex.errors import CorruptArchiveError


def _make_ksl(
    width: int,
    height: int,
    pixels: bytes,
    *,
    key_a: int = 0x5A,
    key_b: int = 0xA5,
    data_length: int | None = None,
    reserved: int = 0,
    signature: bytes = b"KSLM",
) -> bytes:
    key = (key_a ^ key_b) & 0xFF
    encoded = bytes(b ^ key for b in pixels)
    length = len(encoded) if data_length is None else data_length
    header = struct.pack(
        "<4sBBHiII",
        signature,
        key_a & 0xFF,
        key_b & 0xFF,
        reserved & 0xFFFF,
        length,
        width,
        height,
    )
    return header + encoded


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("KSL")
    assert decoder is not None
    assert isinstance(decoder, KScriptKslDecoder)
    assert decoder.tag == "KSL"
    assert decoder.extensions == ("ksl",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = KScriptKslDecoder()
    valid = _make_ksl(2, 2, bytes([0, 64, 128, 255]))
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, KScriptKslDecoder)

    assert decoder.probe(BinaryReader(b"KSLM")) is False
    assert decoder.probe(BinaryReader(b"KSLX" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_and_decode_pixels() -> None:
    width, height = 4, 3
    pixels = bytes(range(0, width * height * 17, 17))
    data = _make_ksl(width, height, pixels, key_a=0x3C, key_b=0x91, reserved=0x1234)

    decoder = KScriptKslDecoder()
    reader = BinaryReader(data, name="sample.ksl")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 8
    assert meta.format == "KSL"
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


def test_decode_zero_key_and_trailing_padding() -> None:
    width, height = 3, 2
    pixels = bytes([10, 20, 30, 40, 50, 60])
    padded = _make_ksl(width, height, pixels + b"\xAA\xBB", key_a=0x42, key_b=0x42)

    decoder = KScriptKslDecoder()
    decoded = decoder.decode(BinaryReader(padded, name="padded.ksl"))
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    assert decoded.pixels == pixels


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"KSLM" + b"\x00" * 12,  # truncated header
        _make_ksl(1, 1, b"\x00", signature=b"BAD!"),  # invalid signature
        _make_ksl(0, 4, b""),  # zero width
        _make_ksl(4, 0, b""),  # zero height
        _make_ksl(MAX_IMAGE_DIM + 1, 1, b""),  # exceeds MAX_IMAGE_DIM
        _make_ksl(2, 2, b"\x00" * 4, data_length=-1),  # negative data_length
        _make_ksl(2, 2, b"\x00" * 4, data_length=3),  # data_length < width * height
        _make_ksl(4, 4, b"\x00" * 15, data_length=16),  # truncated pixel stream
        _make_ksl(2, 2, b"\x00" * 4, data_length=10),  # declared padding truncated
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = KScriptKslDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.ksl"))
