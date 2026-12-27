"""Integration tests for the native Masys ALP/MEGU image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    MAX_IMAGE_PIXELS,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.masys_alp import MasysAlpDecoder
from garex.errors import CorruptArchiveError


def _make_alp(
    width: int,
    height: int,
    payload: bytes,
    *,
    flag: int = 0,
    unpacked_size: int | None = None,
    signature: bytes = b"ALPd",
    reserved: bytes = b"\x00\x00\x00\x00",
) -> bytes:
    size = width * height if unpacked_size is None else unpacked_size
    header = struct.pack(
        "<4sBII4sI",
        signature,
        flag,
        width,
        height,
        reserved,
        size,
    )
    return header + payload


def _alp_val(level: int) -> int:
    return ((level & 0x7F) * 0xFF // 0x40) & 0xFF


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("ALP/MEGU")
    assert decoder is not None
    assert isinstance(decoder, MasysAlpDecoder)
    assert decoder.tag == "ALP/MEGU"
    assert decoder.extensions == ("alp",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = MasysAlpDecoder()
    valid = _make_alp(2, 2, bytes([0x00, 0x20, 0x40, 0x10]))
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, MasysAlpDecoder)

    assert decoder.probe(BinaryReader(b"ALPd")) is False
    assert decoder.probe(BinaryReader(_make_alp(2, 2, b"", flag=1))) is False
    assert decoder.probe(BinaryReader(_make_alp(2, 2, b"", signature=b"ALP0"))) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_and_decode_literals_and_rle_to_png() -> None:
    width, height = 4, 3
    # Row 0: 4 literal tokens (levels 0, 16, 32, 64)
    # Row 1: RLE run of 4 pixels at level 48
    # Row 2: RLE run of 3 pixels at level 64 + 1 literal at level 8
    payload = (
        bytes([0x00, 0x10, 0x20, 0x40])
        + struct.pack("<BH", 0x80 | 0x30, 4)
        + struct.pack("<BH", 0x80 | 0x40, 3)
        + bytes([0x08])
    )
    expected = bytes(
        [
            _alp_val(0x00),
            _alp_val(0x10),
            _alp_val(0x20),
            _alp_val(0x40),
            *([_alp_val(0x30)] * 4),
            *([_alp_val(0x40)] * 3),
            _alp_val(0x08),
        ]
    )

    data = _make_alp(width, height, payload)
    reader = BinaryReader(data, name="alpha.alp")
    decoder = MasysAlpDecoder()

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 8
    assert meta.format == "ALP/MEGU"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    assert decoded.pixels == expected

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


def test_decode_slices_padded_unpacked_size_and_handles_early_eof() -> None:
    width, height = 2, 2
    # Header declares unpacked_size=6 (padded), stream emits only 2 pixels then EOF.
    data = _make_alp(width, height, bytes([0x40, 0x20]), unpacked_size=6)
    decoder = MasysAlpDecoder()
    decoded = decoder.decode(BinaryReader(data, name="padded.alp"))
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    assert decoded.pixels == bytes([_alp_val(0x40), _alp_val(0x20), 0, 0])


def test_decode_byte_wrap_above_0x40() -> None:
    # Matches C# (byte)((ctl & 0x7F) * 0xFF / 0x40) wraparound behavior.
    data = _make_alp(1, 1, bytes([0x41]))
    decoder = MasysAlpDecoder()
    decoded = decoder.decode(BinaryReader(data, name="wrap.alp"))
    assert decoded.pixels == bytes([((0x41 * 0xFF) // 0x40) & 0xFF])


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"ALPd\x00\x01\x00\x00\x00",  # truncated header (< 0x15 bytes)
        _make_alp(1, 1, b"\x00", signature=b"BAD!"),  # invalid signature
        _make_alp(1, 1, b"\x00", flag=1),  # non-zero header flag
        _make_alp(0, 4, b""),  # zero width
        _make_alp(4, 0, b""),  # zero height
        _make_alp(MAX_IMAGE_DIM + 1, 1, b""),  # exceeds MAX_IMAGE_DIM
        _make_alp(4, 4, b"\x00", unpacked_size=8),  # unpacked_size < width * height
        _make_alp(1, 1, b"\x00", unpacked_size=MAX_IMAGE_PIXELS + 1),  # exceeds pixel limit
        _make_alp(2, 2, bytes([0x80 | 0x40, 0x04])),  # truncated uint16 RLE count
        _make_alp(2, 2, struct.pack("<BH", 0x80 | 0x40, 5)),  # RLE run overflows output
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = MasysAlpDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.alp"))
