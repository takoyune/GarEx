"""Integration tests for the native YU-RIS YCG image decoder."""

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
from garex.backends.native.images.yuris_ycg import YurisYcgDecoder
from garex.errors import CorruptArchiveError


def _make_ycg(
    width: int,
    height: int,
    part1: bytes,
    part2: bytes,
    *,
    signature: bytes = b"YCG\x00",
    bpp: int = 32,
    method: int = 1,
    unpacked_size_1: int | None = None,
    unpacked_size_2: int | None = None,
    compressed_size_1: int | None = None,
    compressed_size_2: int | None = None,
    comp1_raw: bytes | None = None,
    comp2_raw: bytes | None = None,
) -> bytes:
    """Build a synthetic YCG binary stream."""
    c1 = zlib.compress(part1) if comp1_raw is None else comp1_raw
    c2 = zlib.compress(part2) if comp2_raw is None else comp2_raw
    u1 = len(part1) if unpacked_size_1 is None else unpacked_size_1
    u2 = len(part2) if unpacked_size_2 is None else unpacked_size_2
    cs1 = len(c1) if compressed_size_1 is None else compressed_size_1
    cs2 = len(c2) if compressed_size_2 is None else compressed_size_2

    header = bytearray(0x38)
    header[0x00:0x04] = signature
    struct.pack_into("<IIii", header, 0x04, width, height, bpp, method)
    struct.pack_into("<ii", header, 0x20, u1, cs1)
    struct.pack_into("<ii", header, 0x30, u2, cs2)
    return bytes(header) + c1 + c2


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("YCG")
    assert decoder is not None
    assert isinstance(decoder, YurisYcgDecoder)
    assert decoder.tag == "YCG"
    assert decoder.extensions == ("ycg",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = YurisYcgDecoder()
    valid = _make_ycg(1, 1, b"\x00\x00\xFF\xFF", b"")

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), YurisYcgDecoder)

    assert decoder.probe(BinaryReader(b"YCG\x00")) is False
    assert decoder.probe(BinaryReader(b"YCGX" + b"\x00" * 0x40)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_decode_and_encode_png() -> None:
    # 2x2 BGRA32 split across two zlib chunks (top row + bottom row).
    row0_bgra = bytes([
        0, 0, 255, 255,     # (0,0) red, opaque
        0, 255, 0, 128,     # (1,0) green, semi-transparent
    ])
    row1_bgra = bytes([
        255, 0, 0, 200,     # (0,1) blue, alpha=200
        255, 255, 255, 0,   # (1,1) white, transparent
    ])
    data = _make_ycg(2, 2, row0_bgra, row1_bgra)

    decoder = YurisYcgDecoder()
    reader = BinaryReader(data, name="sample.ycg")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "YCG"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([
        255, 0, 0, 255,
        0, 255, 0, 128,
        0, 0, 255, 200,
        255, 255, 255, 0,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 6)


def test_decode_asymmetric_chunk_split() -> None:
    # 2x1 image with all pixels in chunk 1 and empty chunk 2.
    pixels_bgra = bytes([10, 20, 30, 40, 50, 60, 70, 80])
    data = _make_ycg(2, 1, pixels_bgra, b"")

    decoder = YurisYcgDecoder()
    decoded = decoder.decode(BinaryReader(data, name="asym.ycg"))
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([30, 20, 10, 40, 70, 60, 50, 80])


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"YCG\x00" + b"\x00" * 0x10,  # truncated header
        _make_ycg(1, 1, b"\x00\x00\x00\xFF", b"", signature=b"BAD\x00"),  # invalid signature
        _make_ycg(0, 1, b"", b""),  # zero width
        _make_ycg(1, 0, b"", b""),  # zero height
        _make_ycg(MAX_IMAGE_DIM + 1, 1, b"", b""),  # exceeds MAX_IMAGE_DIM
        _make_ycg(1, 1, b"\x00\x00\x00\xFF", b"", bpp=0),  # invalid bpp
        _make_ycg(1, 1, b"\x00\x00\x00\xFF", b"", unpacked_size_1=-1),  # negative unpacked size
        _make_ycg(1, 1, b"\x00\x00\x00\xFF", b"", compressed_size_1=0),  # zero compressed size
    ],
)
def test_corrupt_header_raises(bad_data: bytes) -> None:
    decoder = YurisYcgDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.ycg"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.ycg"))


@pytest.mark.parametrize(
    "bad_data",
    [
        _make_ycg(1, 1, b"\x00\x00\x00\xFF", b"", method=2),  # YSSnp not implemented
        _make_ycg(1, 1, b"\x00\x00\x00\xFF", b"", method=99),  # unknown compression method
        _make_ycg(2, 1, b"\x00\x00\x00\xFF", b""),  # unpacked total < width*height*4
        _make_ycg(1, 1, b"\x00\x00\x00\xFF", b"\x00\x00\x00\xFF"),  # unpacked total > width*height*4
        _make_ycg(1, 1, b"\x00\x00\x00\xFF", b"", compressed_size_2=9999),  # payload out of bounds
        _make_ycg(1, 1, b"\x00\x00\x00\xFF", b"", comp1_raw=b"not-zlib"),  # corrupt chunk 1
        _make_ycg(1, 1, b"\x00\x00", b"\x00\x00", comp2_raw=b"not-zlib"),  # corrupt chunk 2
        _make_ycg(1, 1, b"\x00\x00\x00\xFF", b"", unpacked_size_1=2, unpacked_size_2=2),  # size mismatch
    ],
)
def test_corrupt_payload_raises(bad_data: bytes) -> None:
    decoder = YurisYcgDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad_payload.ycg"))
