"""Integration tests for the native Crowd CWD image decoder."""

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
from garex.backends.native.images.crowd_cwd import CrowdCwdDecoder
from garex.errors import CorruptArchiveError

_SIGNATURE = b"cwd format  - version 1.00 -"
_KEY_BASE = 0x259A


def _make_cwd(
    width: int,
    height: int,
    pixels: bytes,
    *,
    key_byte: int = 0x42,
    signature: bytes = _SIGNATURE,
) -> bytes:
    """Build a synthetic CWD binary stream."""
    header = bytearray(0x38)
    header[: len(signature)] = signature[: len(header)]
    key = (key_byte + _KEY_BASE) & 0xFFFFFFFF
    enc_w = (width - key) & 0xFFFFFFFF
    enc_h = (height - key) & 0xFFFFFFFF
    struct.pack_into("<II", header, 0x2C, enc_w, enc_h)
    header[0x34] = key_byte & 0xFF
    return bytes(header) + pixels


def _pack_bgr555(r: int, g: int, b: int) -> bytes:
    """Pack 5-bit channel values (0..31) into little-endian BGR555."""
    val = ((r & 0x1F) << 10) | ((g & 0x1F) << 5) | (b & 0x1F)
    return struct.pack("<H", val)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("CWD")
    assert decoder is not None
    assert isinstance(decoder, CrowdCwdDecoder)
    assert decoder.tag == "CWD"
    assert decoder.extensions == (".cwd",)
    assert decoder.aliases == ()


def test_probe_accepts_valid_and_rejects_invalid() -> None:
    decoder = CrowdCwdDecoder()
    valid = _make_cwd(1, 1, _pack_bgr555(31, 0, 0))
    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), CrowdCwdDecoder)

    assert decoder.probe(BinaryReader(b"")) is False
    assert decoder.probe(BinaryReader(_SIGNATURE)) is False  # shorter than 0x38
    assert decoder.probe(BinaryReader(b"cwd format - version 1.00 -" + b"\x00" * 30)) is False


def test_read_meta_decode_and_encode_png() -> None:
    # 2x2 BGR555: red, green / blue, white
    pixels = (
        _pack_bgr555(31, 0, 0)
        + _pack_bgr555(0, 31, 0)
        + _pack_bgr555(0, 0, 31)
        + _pack_bgr555(31, 31, 31)
    )
    data = _make_cwd(2, 2, pixels, key_byte=0x7F)
    decoder = CrowdCwdDecoder()
    reader = BinaryReader(data, name="sample.cwd")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 15
    assert meta.format == "CWD"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,
        0, 255, 0,
        0, 0, 255,
        255, 255, 255,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 2)


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        _SIGNATURE,  # truncated header (< 0x38)
        _make_cwd(1, 1, b"\x00\x00", signature=b"cwd format - version 9.99 --"),  # invalid sig
        _make_cwd(0, 2, b""),  # zero width
        _make_cwd(2, 0, b""),  # zero height
        _make_cwd(MAX_IMAGE_DIM + 1, 1, b""),  # exceeds MAX_IMAGE_DIM
        _make_cwd(1, MAX_IMAGE_DIM + 1, b""),  # exceeds MAX_IMAGE_DIM
    ],
)
def test_invalid_sig_and_dims_raise(bad_data: bytes) -> None:
    decoder = CrowdCwdDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.cwd"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.cwd"))


@pytest.mark.parametrize(
    "bad_data",
    [
        _make_cwd(2, 2, b""),  # missing pixel payload
        _make_cwd(2, 2, b"\x00" * 7),  # truncated pixel payload (needs 8 bytes)
    ],
)
def test_corrupt_pixel_bounds_raise(bad_data: bytes) -> None:
    decoder = CrowdCwdDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="trunc.cwd"))
