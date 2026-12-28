"""Integration tests for the native GEM/VnEngine ZAW image decoder."""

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
from garex.backends.native.images.vnengine_zaw import VnEngineZawDecoder
from garex.errors import CorruptArchiveError


def _make_zaw(
    width: int,
    height: int,
    fmt_code: int,
    raw_pixels: bytes,
    *,
    offset_x: int = 0,
    offset_y: int = 0,
    signature: bytes = b"ZAW\x00",
    corrupt_crc: bool = False,
    payload_override: bytes | None = None,
) -> bytes:
    """Build a synthetic ZAW image stream with valid header CRC-32."""
    header = bytearray(0x40)
    header[0:4] = signature
    header[12] = fmt_code
    struct.pack_into("<IIii", header, 0x10, width, height, offset_x, offset_y)
    crc = zlib.crc32(header) & 0xFFFFFFFF
    if corrupt_crc:
        crc ^= 0x12345678
    struct.pack_into("<I", header, 4, crc)
    payload = zlib.compress(raw_pixels, level=6) if payload_override is None else payload_override
    return bytes(header) + payload


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("ZAW")
    assert decoder is not None
    assert isinstance(decoder, VnEngineZawDecoder)
    assert decoder.tag == "ZAW"
    assert decoder.extensions == ("zaw",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = VnEngineZawDecoder()
    valid = _make_zaw(1, 1, 1, b"\x11\x22\x33")

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), VnEngineZawDecoder)

    assert decoder.probe(BinaryReader(b"")) is False
    assert decoder.probe(BinaryReader(b"ZAW\x00" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(_make_zaw(1, 1, 1, b"\x00\x00\x00", signature=b"BAD\x00"))) is False
    assert decoder.probe(BinaryReader(_make_zaw(1, 1, 1, b"\x00\x00\x00", corrupt_crc=True))) is False


def test_decode_24bpp_and_encode_png() -> None:
    raw = bytes([
        255, 0, 0,    0, 255, 0,
        0, 0, 255,    255, 255, 255,
    ])
    data = _make_zaw(2, 2, 1, raw, offset_x=-12, offset_y=34)

    decoder = VnEngineZawDecoder()
    reader = BinaryReader(data, name="rgb.zaw")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "ZAW"
    assert meta.offset_x == -12
    assert meta.offset_y == 34

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.offset_x == -12
    assert decoded.offset_y == 34
    assert decoded.pixels == raw

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 2)


def test_decode_8bpp_grayscale_and_encode_png() -> None:
    raw = bytes([0, 64, 128, 255])
    data = _make_zaw(2, 2, 0, raw)

    decoder = VnEngineZawDecoder()
    reader = BinaryReader(data, name="gray.zaw")
    meta = decoder.read_meta(reader)
    assert meta.bpp == 8

    decoded = decoder.decode(reader)
    assert decoded.mode == "L"
    assert decoded.pixels == raw

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert png_bytes[25] == 0  # grayscale


def test_decode_16bpp_gray_with_scaled_alpha() -> None:
    # (gray, raw_alpha): 0x40 -> 0x7F, 0x80 -> 0xFF, 0xC0 -> clamped 0xFF
    raw = bytes([
        10, 0x00,
        20, 0x40,
        30, 0x80,
        40, 0xC0,
    ])
    data = _make_zaw(2, 2, 2, raw)

    decoder = VnEngineZawDecoder()
    reader = BinaryReader(data, name="gray_alpha.zaw")
    meta = decoder.read_meta(reader)
    assert meta.bpp == 16

    decoded = decoder.decode(reader)
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([
        10, 10, 10, 0x00,
        20, 20, 20, 0x7F,
        30, 30, 30, 0xFF,
        40, 40, 40, 0xFF,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert png_bytes[25] == 6  # RGBA


def test_decode_32bpp_rgba_with_scaled_alpha() -> None:
    raw = bytes([
        255, 0, 0, 0x40,     # red, half alpha
        0, 128, 255, 0x80,   # blue-ish, full alpha
    ])
    data = _make_zaw(2, 1, 3, raw)

    decoder = VnEngineZawDecoder()
    reader = BinaryReader(data, name="rgba.zaw")
    meta = decoder.read_meta(reader)
    assert meta.bpp == 32

    decoded = decoder.decode(reader)
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([
        255, 0, 0, 0x7F,
        0, 128, 255, 0xFF,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert png_bytes[25] == 6  # RGBA


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"ZAW\x00" + b"\x00" * 0x20,  # truncated header
        _make_zaw(1, 1, 1, b"\x00\x00\x00", signature=b"NOPE"),  # invalid signature
        _make_zaw(1, 1, 1, b"\x00\x00\x00", corrupt_crc=True),  # bad CRC-32
        _make_zaw(0, 2, 1, b""),  # zero width
        _make_zaw(2, 0, 1, b""),  # zero height
        _make_zaw(MAX_IMAGE_DIM + 1, 1, 1, b""),  # exceeds MAX_IMAGE_DIM
    ],
)
def test_corrupt_header_raises(bad_data: bytes) -> None:
    decoder = VnEngineZawDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.zaw"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.zaw"))


@pytest.mark.parametrize(
    "bad_data",
    [
        _make_zaw(2, 2, 1, b"", payload_override=b""),  # missing payload
        _make_zaw(2, 2, 1, b"", payload_override=b"not-valid-zlib"),  # corrupt zlib
        _make_zaw(2, 2, 1, b"\x00" * 6),  # decompressed payload too short
        _make_zaw(2, 2, 1, b"\x00" * 20),  # decompressed payload exceeds expected size
    ],
)
def test_corrupt_payload_raises(bad_data: bytes) -> None:
    decoder = VnEngineZawDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad_payload.zaw"))
