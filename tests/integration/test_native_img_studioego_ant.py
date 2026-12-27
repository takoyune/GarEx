"""Integration tests for the native Studio e.go! ANT image decoder."""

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
from garex.backends.native.images.studioego_ant import StudioEgoAntDecoder
from garex.errors import CorruptArchiveError


def _make_ant(
    width: int,
    height: int,
    payload: bytes,
    *,
    reserved1: bytes = b"\x00" * 8,
    reserved2: bytes = b"\x00" * 4,
) -> bytes:
    header = struct.pack("<4s8sII4s", b"ANTI", reserved1, width, height, reserved2)
    return header + payload


def _encode_ant_rows(rows: list[list[tuple[int, int, int, int]]]) -> bytes:
    """Encode RGBA rows into ANT alpha-RLE BGRA stream."""
    out = bytearray()
    for row in rows:
        i = 0
        while i < len(row):
            r, g, b, a = row[i]
            if a == 0:
                run = 0
                while i + run < len(row) and row[i + run][3] == 0 and run < 255:
                    run += 1
                out.extend((0, run))
                i += run
            else:
                out.extend((a, b, g, r))
                i += 1
        out.extend((0, 0))
    return bytes(out)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("ANT")
    assert decoder is not None
    assert isinstance(decoder, StudioEgoAntDecoder)
    assert decoder.tag == "ANT"
    assert decoder.extensions == ("ant",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = StudioEgoAntDecoder()
    valid = _make_ant(1, 1, bytes((255, 0, 0, 255, 0, 0)))
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, StudioEgoAntDecoder)

    assert decoder.probe(BinaryReader(b"ANTI")) is False
    assert decoder.probe(BinaryReader(b"ANTX" + b"\x00" * 20)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_and_decode_pixels() -> None:
    rows = [
        [(255, 0, 0, 255), (0, 0, 0, 0), (0, 255, 0, 128)],
        [(0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 255, 200)],
    ]
    width, height = 3, 2
    payload = _encode_ant_rows(rows)
    data = _make_ant(
        width,
        height,
        payload,
        reserved1=b"\x01\x02\x03\x04\x05\x06\x07\x08",
        reserved2=b"\xaa\xbb\xcc\xdd",
    )

    decoder = StudioEgoAntDecoder()
    reader = BinaryReader(data, name="sample.ant")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 32
    assert meta.format == "ANT"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "RGBA"
    expected_rgba = bytes(channel for row in rows for px in row for channel in px)
    assert decoded.pixels == expected_rgba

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
    assert color_type == 6  # RGBA


def test_decode_reaches_end_without_trailing_row_terminator() -> None:
    # Single 2x1 row filling the entire buffer with no trailing 0x00 0x00
    payload = bytes((255, 10, 20, 30, 128, 40, 50, 60))
    data = _make_ant(2, 1, payload)

    decoder = StudioEgoAntDecoder()
    decoded = decoder.decode(BinaryReader(data, name="exact.ant"))
    assert decoded.pixels == bytes((30, 20, 10, 255, 60, 50, 40, 128))


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"ANTI" + b"\x00" * 10,  # truncated header
        _make_ant(1, 1, b"\x00\x00").replace(b"ANTI", b"BAD!", 1),  # bad signature
        _make_ant(0, 2, b""),  # zero width
        _make_ant(2, 0, b""),  # zero height
        _make_ant(MAX_IMAGE_DIM + 1, 1, b""),  # exceeds MAX_IMAGE_DIM
        _make_ant(2, 1, b""),  # truncated alpha byte
        _make_ant(2, 1, b"\x00"),  # truncated skip count byte
        _make_ant(2, 1, b"\xff\x11\x22"),  # truncated BGR triplet
        _make_ant(2, 1, b"\x00\x03"),  # skip run overflows buffer (3 > 2 pixels)
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = StudioEgoAntDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.ant"))
