"""Integration tests for the native Mixwill PB00 image decoder."""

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
from garex.backends.native.images.mixwill_pb00 import MixwillPb00Decoder
from garex.errors import CorruptArchiveError


def _rle_literal(values: bytes) -> bytes:
    assert 1 <= len(values) <= 128
    return bytes((len(values) - 1,)) + values


def _rle_repeat(value: int, count: int) -> bytes:
    assert 2 <= count <= 129
    b = 1 - count
    return struct.pack("<bB", b, value)


def _make_pb00(
    width: int,
    height: int,
    planes: list[bytes],
    *,
    channels: int | None = None,
    channel_table: tuple[int, int, int, int] | None = None,
    signature: bytes = b"PB00",
) -> bytes:
    ch = len(planes) if channels is None else channels
    if channel_table is None:
        lengths = [len(p) for p in planes] + [0] * (4 - len(planes))
        table = tuple(lengths[:4])
    else:
        table = channel_table
    header = struct.pack("<4siII4i", signature, ch, width, height, *table)
    return header + b"".join(planes)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("PB00")
    assert decoder is not None
    assert isinstance(decoder, MixwillPb00Decoder)
    assert decoder.tag == "PB00"
    assert decoder.description == "Mixwill soft image format"
    assert decoder.extensions == ("pb",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = MixwillPb00Decoder()
    valid = _make_pb00(1, 1, [_rle_literal(b"\xff"), _rle_literal(b"\x00"), _rle_literal(b"\x80")])

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), MixwillPb00Decoder)

    assert decoder.probe(BinaryReader(b"PB00")) is False
    assert decoder.probe(BinaryReader(b"PB01" + b"\x00" * 0x20)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_decode_rgb_and_encode_png() -> None:
    # 2x2 RGB image (4 pixels):
    #   (10, 200, 30), (20, 200, 40), (30, 200, 50), (40, 200, 50)
    r_plane = _rle_literal(bytes([10, 20, 30, 40]))
    g_plane = _rle_repeat(200, 4)
    b_plane = _rle_literal(bytes([30, 40])) + _rle_repeat(50, 2)
    data = _make_pb00(2, 2, [r_plane, g_plane, b_plane])

    decoder = MixwillPb00Decoder()
    reader = BinaryReader(data, name="sample.pb")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "PB00"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        10, 200, 30,
        20, 200, 40,
        30, 200, 50,
        40, 200, 50,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 2)


def test_read_meta_decode_rgba_and_encode_png() -> None:
    # 2x1 RGBA image with distinct R, G, B, A planes
    r_plane = _rle_literal(bytes([255, 0]))
    g_plane = _rle_literal(bytes([128, 64]))
    b_plane = _rle_repeat(16, 2)
    a_plane = _rle_literal(bytes([255, 100]))
    data = _make_pb00(2, 1, [r_plane, g_plane, b_plane, a_plane])

    decoder = MixwillPb00Decoder()
    reader = BinaryReader(data, name="alpha.pb")

    meta = decoder.read_meta(reader)
    assert meta.bpp == 32

    decoded = decoder.decode(reader)
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([
        255, 128, 16, 255,
        0, 64, 16, 100,
    ])

    png_bytes = encode_png(decoded)
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert (ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type) == (
        13,
        b"IHDR",
        2,
        1,
        8,
        6,
    )


def test_control_byte_minus_128_repeats_129_times() -> None:
    # Matches ImagePB00.cs: count = 1 - (-128) = 129
    r_plane = _rle_repeat(0xAA, 129)
    g_plane = _rle_repeat(0x55, 129)
    b_plane = _rle_repeat(0x11, 129)
    data = _make_pb00(129, 1, [r_plane, g_plane, b_plane])

    decoder = MixwillPb00Decoder()
    decoded = decoder.decode(BinaryReader(data, name="repeat129.pb"))
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([0xAA, 0x55, 0x11]) * 129


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"PB00" + b"\x00" * 10,  # truncated header
        _make_pb00(1, 1, [b"", b"", b""], signature=b"BAD0"),  # invalid signature
        _make_pb00(1, 1, [b"", b""], channels=2),  # unsupported channel count
        _make_pb00(1, 1, [b"", b"", b"", b"", b""], channels=5),  # unsupported channel count
        _make_pb00(0, 2, [b"", b"", b""]),  # zero width
        _make_pb00(2, 0, [b"", b"", b""]),  # zero height
        _make_pb00(MAX_IMAGE_DIM + 1, 1, [b"", b"", b""]),  # exceeds MAX_IMAGE_DIM
        _make_pb00(1, 1, [b"", b"", b""], channel_table=(-1, 0, 0, 0)),  # negative length
    ],
)
def test_corrupt_header_raises(bad_data: bytes) -> None:
    decoder = MixwillPb00Decoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.pb"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.pb"))


@pytest.mark.parametrize(
    "bad_data",
    [
        # Channel table declares more bytes than stream provides
        _make_pb00(1, 1, [b"\x00"], channel_table=(10, 0, 0, 0), channels=3),
        # Truncated literal run (ctl=2 expects 3 literal bytes, only 1 present)
        _make_pb00(3, 1, [bytes([2, 0xFF]), b"", b""]),
        # Truncated repeat run (ctl=-1 missing repeat value byte)
        _make_pb00(2, 1, [bytes([0xFF]), b"", b""]),
        # Literal run overflows output pixel count (3 pixels into 2x1 image)
        _make_pb00(2, 1, [_rle_literal(b"\x01\x02\x03"), b"", b""]),
        # Repeat run overflows output pixel count (3 pixels into 2x1 image)
        _make_pb00(2, 1, [_rle_repeat(0x7F, 3), b"", b""]),
    ],
)
def test_corrupt_payload_raises(bad_data: bytes) -> None:
    decoder = MixwillPb00Decoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad_payload.pb"))
