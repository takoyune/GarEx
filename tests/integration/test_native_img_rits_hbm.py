"""Integration tests for the native Rits HBM image decoder."""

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
from garex.backends.native.images.rits_hbm import RitsHbmDecoder
from garex.errors import CorruptArchiveError

# BGR555 constants (little-endian uint16)
_BGR555_RED = 0x7C00    # (31, 0, 0) -> RGB (255, 0, 0)
_BGR555_GREEN = 0x03E0  # (0, 31, 0) -> RGB (0, 255, 0)
_BGR555_BLUE = 0x001F   # (0, 0, 31) -> RGB (0, 0, 255)
_BGR555_WHITE = 0x7FFF  # (31, 31, 31) -> RGB (255, 255, 255)


def _make_hbm(
    width: int,
    height: int,
    raw_pixels: bytes,
    *,
    compressed: bool = False,
    flipped: bool = False,
    signature: bytes = b"HBM\x00",
    comp_extra: bytes = b"\x00\x00\x00\x00",
) -> bytes:
    flags = (0x10 if compressed else 0) | (0x20 if flipped else 0)
    header = struct.pack("<4sIIBBBB", signature, width, height, flags, 0, 0, 0)
    if compressed:
        return header + comp_extra + zlib.compress(raw_pixels)
    return header + raw_pixels


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("HBM")
    assert decoder is not None
    assert isinstance(decoder, RitsHbmDecoder)
    assert decoder.tag == "HBM"
    assert decoder.description == "Rit's image format"
    assert decoder.extensions == ("hbm",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = RitsHbmDecoder()
    valid = _make_hbm(1, 1, struct.pack("<HH", _BGR555_RED, 0))

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), RitsHbmDecoder)

    assert decoder.probe(BinaryReader(b"HBM\x00")) is False
    assert decoder.probe(BinaryReader(b"HBM1" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_decode_uncompressed_top_down_and_encode_png() -> None:
    # 2x2 image, stride = 4 bytes (exact fit)
    row_top = struct.pack("<HH", _BGR555_RED, _BGR555_GREEN)
    row_bot = struct.pack("<HH", _BGR555_BLUE, _BGR555_WHITE)
    data = _make_hbm(2, 2, row_top + row_bot, compressed=False, flipped=False)

    decoder = RitsHbmDecoder()
    reader = BinaryReader(data, name="sample.hbm")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 16
    assert meta.format == "HBM"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,    0, 255, 0,
        0, 0, 255,    255, 255, 255,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 2)


def test_decode_uncompressed_flipped() -> None:
    # Bottom-up 2x2 image
    row_bot = struct.pack("<HH", _BGR555_BLUE, _BGR555_WHITE)
    row_top = struct.pack("<HH", _BGR555_RED, _BGR555_GREEN)
    data = _make_hbm(2, 2, row_bot + row_top, compressed=False, flipped=True)

    decoder = RitsHbmDecoder()
    decoded = decoder.decode(BinaryReader(data, name="flipped.hbm"))
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,    0, 255, 0,
        0, 0, 255,    255, 255, 255,
    ])


def test_decode_compressed_top_down() -> None:
    row_top = struct.pack("<HH", _BGR555_RED, _BGR555_BLUE)
    row_bot = struct.pack("<HH", _BGR555_GREEN, _BGR555_WHITE)
    data = _make_hbm(
        2,
        2,
        row_top + row_bot,
        compressed=True,
        flipped=False,
        comp_extra=b"\xDE\xAD\xBE\xEF",
    )

    decoder = RitsHbmDecoder()
    reader = BinaryReader(data, name="comp.hbm")
    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 16, "HBM")

    decoded = decoder.decode(reader)
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,    0, 0, 255,
        0, 255, 0,    255, 255, 255,
    ])


def test_decode_compressed_flipped_odd_width_stride() -> None:
    # 3x2 image: 2*3 = 6 bytes per row -> stride = 8 bytes (2 bytes padding)
    row_bot = struct.pack("<HHHH", _BGR555_BLUE, _BGR555_GREEN, _BGR555_RED, 0xFFFF)
    row_top = struct.pack("<HHHH", _BGR555_WHITE, _BGR555_RED, _BGR555_BLUE, 0xFFFF)
    data = _make_hbm(3, 2, row_bot + row_top, compressed=True, flipped=True)

    decoder = RitsHbmDecoder()
    decoded = decoder.decode(BinaryReader(data, name="odd_comp_flip.hbm"))
    assert decoded.width == 3
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 255, 255,  255, 0, 0,    0, 0, 255,
        0, 0, 255,      0, 255, 0,    255, 0, 0,
    ])


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"HBM\x00\x01\x00",  # truncated header
        _make_hbm(1, 1, b"\x00\x00\x00\x00", signature=b"BAD\x00"),  # invalid signature
        _make_hbm(0, 2, b""),  # zero width
        _make_hbm(2, 0, b""),  # zero height
        _make_hbm(MAX_IMAGE_DIM + 1, 1, b""),  # exceeds MAX_IMAGE_DIM
    ],
)
def test_corrupt_header_raises(bad_data: bytes) -> None:
    decoder = RitsHbmDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.hbm"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.hbm"))


@pytest.mark.parametrize(
    "bad_data",
    [
        _make_hbm(2, 2, b"\x00" * 4, compressed=False),  # truncated uncompressed pixels
        struct.pack("<4sIIBBBB", b"HBM\x00", 2, 2, 0x10, 0, 0, 0) + b"\x00\x00\x00\x00",  # missing zlib
        struct.pack("<4sIIBBBB", b"HBM\x00", 2, 2, 0x10, 0, 0, 0) + b"\x00\x00\x00\x00not-zlib",  # bad zlib
        _make_hbm(2, 2, b"\x00" * 4, compressed=True),  # decompressed too short
        _make_hbm(2, 2, b"\x00" * 100, compressed=True),  # decompressed exceeds expected_len
    ],
)
def test_corrupt_payload_raises(bad_data: bytes) -> None:
    decoder = RitsHbmDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad_payload.hbm"))
