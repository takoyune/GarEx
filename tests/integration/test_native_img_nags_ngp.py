"""Integration tests for the native NAGS NGP image decoder."""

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
from garex.backends.native.images.nags_ngp import NagsNgpDecoder
from garex.errors import CorruptArchiveError


def _make_ngp(
    width: int,
    height: int,
    bytes_per_pixel: int,
    raw_pixels: bytes,
    *,
    signature: bytes = b"NGP ",
    packed_size: int | None = None,
    unpacked_size: int | None = None,
    payload: bytes | None = None,
) -> bytes:
    """Build a synthetic NGP image buffer matching the NAGS header layout."""
    compressed = zlib.compress(raw_pixels) if payload is None else payload
    packed = len(compressed) if packed_size is None else packed_size
    unpacked = len(raw_pixels) if unpacked_size is None else unpacked_size

    header = bytearray(0x104)
    header[0:4] = signature
    struct.pack_into("<iIIH", header, 0x12, packed, width, height, bytes_per_pixel)
    struct.pack_into("<i", header, 0x100, unpacked)
    return bytes(header) + compressed


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("NGP")
    assert decoder is not None
    assert isinstance(decoder, NagsNgpDecoder)
    assert decoder.tag == "NGP"
    assert decoder.extensions == ("ngp",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = NagsNgpDecoder()
    valid = _make_ngp(1, 1, 4, b"\x00\x00\xFF\xFF")

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), NagsNgpDecoder)

    assert decoder.probe(BinaryReader(b"NGP ")) is False
    assert decoder.probe(BinaryReader(b"BAD!" + b"\x00" * 0x110)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_decode_32bpp_bgra_and_encode_png() -> None:
    # 2x1 BGRA pixels: red (alpha 128), blue (alpha 255)
    raw_bgra = bytes([
        0, 0, 255, 128,
        255, 0, 0, 255,
    ])
    data = _make_ngp(2, 1, 4, raw_bgra)
    decoder = NagsNgpDecoder()
    reader = BinaryReader(data, name="sample32.ngp")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 1
    assert meta.bpp == 32
    assert meta.format == "NGP"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 1
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([
        255, 0, 0, 128,
        0, 0, 255, 255,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 1, 8, 6)


def test_decode_24bpp_bgr_and_encode_png() -> None:
    # 2x2 BGR pixels: top (red, green), bottom (blue, white)
    raw_bgr = bytes([
        0, 0, 255,      0, 255, 0,
        255, 0, 0,      255, 255, 255,
    ])
    data = _make_ngp(2, 2, 3, raw_bgr)
    decoder = NagsNgpDecoder()
    reader = BinaryReader(data, name="sample24.ngp")

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 24, "NGP")

    decoded = decoder.decode(reader)
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,      0, 255, 0,
        0, 0, 255,      255, 255, 255,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert png_bytes[25] == 2  # RGB


def test_decode_8bpp_grayscale_and_encode_png() -> None:
    raw_gray = bytes([0, 64, 128, 255])
    data = _make_ngp(2, 2, 1, raw_gray)
    decoder = NagsNgpDecoder()
    reader = BinaryReader(data, name="sample8.ngp")

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 8, "NGP")

    decoded = decoder.decode(reader)
    assert decoded.mode == "L"
    assert decoded.pixels == raw_gray

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert png_bytes[25] == 0  # grayscale


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"NGP " + b"\x00" * 0x20,  # truncated header
        _make_ngp(1, 1, 4, b"\x00" * 4, signature=b"BAD!"),  # invalid signature
        _make_ngp(1, 1, 4, b"\x00" * 4, packed_size=0),  # zero packed size
        _make_ngp(1, 1, 4, b"\x00" * 4, packed_size=-1),  # negative packed size
        _make_ngp(1, 1, 4, b"\x00" * 4, unpacked_size=0),  # zero unpacked size
        _make_ngp(1, 1, 4, b"\x00" * 4, unpacked_size=-4),  # negative unpacked size
        _make_ngp(0, 2, 4, b"\x00" * 4),  # zero width
        _make_ngp(2, 0, 4, b"\x00" * 4),  # zero height
        _make_ngp(MAX_IMAGE_DIM + 1, 1, 4, b"\x00" * 4),  # exceeds MAX_IMAGE_DIM
        _make_ngp(1, 1, 2, b"\x00" * 2),  # unsupported 16 bpp
        _make_ngp(2, 2, 4, b"\x00" * 8),  # unpacked size < width * height * bpp/8
        _make_ngp(1, 1, 4, b"\x00" * 4, packed_size=999),  # packed payload out of bounds
    ],
)
def test_corrupt_header_raises(bad_data: bytes) -> None:
    decoder = NagsNgpDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.ngp"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.ngp"))


def test_corrupt_zlib_and_size_mismatch_raise() -> None:
    decoder = NagsNgpDecoder()

    bad_zlib = _make_ngp(1, 1, 4, b"\x00" * 4, payload=b"not-valid-zlib")
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_zlib, name="bad_zlib.ngp"))

    size_mismatch = _make_ngp(1, 1, 4, b"\x00" * 4, unpacked_size=8)
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(size_mismatch, name="mismatch.ngp"))
