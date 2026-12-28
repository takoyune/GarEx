"""Integration tests for the native Foster / BeF C25 image decoder."""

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
from garex.backends.native.images.foster_c25 import FosterC25Decoder
from garex.errors import CorruptArchiveError


def _make_c25(
    width: int,
    height: int,
    row_payloads: list[bytes],
    *,
    count: int = 1,
    offset_x: int = 0,
    offset_y: int = 0,
    frame_offset: int = 12,
    signature: bytes = b"C25\x00",
    padding: bytes = b"",
) -> bytes:
    header = struct.pack("<4siI", signature, count, frame_offset)
    frame_header = struct.pack("<IIii", width, height, offset_x, offset_y)
    data_start = frame_offset + 16 + height * 4

    offsets: list[int] = []
    blob = bytearray()
    for payload in row_payloads:
        offsets.append(data_start + len(blob))
        blob.extend(payload)

    row_table = struct.pack(f"<{len(offsets)}I", *offsets) if offsets else b""
    return header + padding + frame_header + row_table + bytes(blob)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("C25")
    assert decoder is not None
    assert isinstance(decoder, FosterC25Decoder)
    assert decoder.tag == "C25"
    assert decoder.extensions == ("c25",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = FosterC25Decoder()
    valid = _make_c25(1, 1, [bytes((0x81, 0x10, 0x20, 0x30))])
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, FosterC25Decoder)

    assert decoder.probe(BinaryReader(b"C25\x00")) is False
    assert decoder.probe(BinaryReader(struct.pack("<4siI", b"C25\x00", 0, 12))) is False
    assert decoder.probe(BinaryReader(struct.pack("<4siI", b"C24\x00", 1, 12))) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_and_decode_pixels() -> None:
    # 4x2 image exercising:
    # Row 0: opaque 3-BPP (2 px), transparent skip (1 px), 4-BPP alpha (1 px)
    row0 = (
        bytes((0x82, 0x00, 0x00, 0xFF, 0x00, 0xFF, 0x00))  # red, green (opaque)
        + bytes((0x01,))  # skip 1 transparent pixel
        + bytes((0xF1, 0xFF, 0x00, 0x00, 0x80))  # blue with alpha 128
    )
    # Row 1: extended skip (count=0 -> u16 2), extended 3-BPP (count=0x80 -> u16 1),
    #        extended 4-BPP (count=0xF0 -> u16 1)
    row1 = (
        struct.pack("<BH", 0x00, 2)  # skip 2 transparent pixels
        + struct.pack("<BH", 0x80, 1)
        + bytes((0x11, 0x22, 0x33))  # RGB=(0x33, 0x22, 0x11), A=0xFF
        + struct.pack("<BH", 0xF0, 1)
        + bytes((0x44, 0x55, 0x66, 0x77))  # RGBA=(0x66, 0x55, 0x44, 0x77)
    )
    data = _make_c25(
        4,
        2,
        [row0, row1],
        offset_x=12,
        offset_y=-5,
        frame_offset=16,
        padding=b"\xAA\xBB\xCC\xDD",
    )

    decoder = FosterC25Decoder()
    reader = BinaryReader(data, name="sample.c25")

    meta = decoder.read_meta(reader)
    assert meta.width == 4
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "C25"
    assert meta.offset_x == 12
    assert meta.offset_y == -5

    decoded = decoder.decode(reader)
    assert decoded.width == 4
    assert decoded.height == 2
    assert decoded.mode == "RGBA"
    assert decoded.offset_x == 12
    assert decoded.offset_y == -5

    expected = bytes(
        [
            # Row 0
            0xFF, 0x00, 0x00, 0xFF,
            0x00, 0xFF, 0x00, 0xFF,
            0x00, 0x00, 0x00, 0x00,
            0x00, 0x00, 0xFF, 0x80,
            # Row 1
            0x00, 0x00, 0x00, 0x00,
            0x00, 0x00, 0x00, 0x00,
            0x33, 0x22, 0x11, 0xFF,
            0x66, 0x55, 0x44, 0x77,
        ]
    )
    assert decoded.pixels == expected

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert png_w == 4
    assert png_h == 2
    assert bit_depth == 8
    assert color_type == 6  # RGBA


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"C25\x00\x01\x00",  # truncated header
        _make_c25(1, 1, [b"\x01"], signature=b"BAD\x00"),  # invalid signature
        _make_c25(1, 1, [b"\x01"], count=0),  # zero frame count
        _make_c25(1, 1, [b"\x01"], count=-3),  # negative frame count
        struct.pack("<4siI", b"C25\x00", 1, 4),  # frame offset overlaps header
        struct.pack("<4siI", b"C25\x00", 1, 100),  # frame offset out of bounds
        _make_c25(0, 1, [b""]),  # zero width
        _make_c25(1, 0, []),  # zero height
        _make_c25(MAX_IMAGE_DIM + 1, 1, [b""]),  # exceeds MAX_IMAGE_DIM
        struct.pack("<4siIIIii", b"C25\x00", 1, 12, 2, 2, 0, 0),  # truncated row table
        struct.pack("<4siIIIiiI", b"C25\x00", 1, 12, 1, 1, 0, 0, 999),  # bad row offset
        _make_c25(2, 1, [bytes((0x03,))]),  # skip run overflows width
        _make_c25(2, 1, [bytes((0x83,)) + b"\x00" * 9]),  # 3-BPP run overflows width
        _make_c25(2, 1, [struct.pack("<BH", 0x00, 0)]),  # zero extended skip count
        _make_c25(2, 1, [struct.pack("<BH", 0x80, 0)]),  # zero extended literal count
        _make_c25(2, 1, [bytes((0x82, 0x11, 0x22))]),  # truncated 3-BPP data
        _make_c25(1, 1, [bytes((0xF1, 0x11, 0x22))]),  # truncated 4-BPP data
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = FosterC25Decoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.c25"))
