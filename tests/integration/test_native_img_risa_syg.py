"""Integration tests for the pure-Python Risa SYG image decoder."""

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
from garex.errors import CorruptArchiveError


def _make_syg(
    width: int,
    height: int,
    bgr_pixels: bytes,
    *,
    alpha_offset: int = 0,
    alpha_plane: bytes = b"",
    padding_before_alpha: bytes = b"",
    signature: bytes = b"$SYG",
) -> bytes:
    header = (
        signature
        + b"\x00" * 12  # 0x04..0x0F reserved
        + struct.pack("<II", width, height)  # 0x10..0x17
        + b"\x00" * 4  # 0x18..0x1B reserved
        + struct.pack("<I", alpha_offset)  # 0x1C..0x1F
    )
    assert len(header) == 0x20
    return header + bgr_pixels + padding_before_alpha + alpha_plane


def test_registry_and_metadata_fields() -> None:
    dec = get_native_image_decoder("SYG")
    assert dec is not None
    assert dec.tag == "SYG"
    assert dec.extensions == ("syg",)
    assert dec.aliases == ()


def test_probe_accepts_valid_and_rejects_invalid() -> None:
    dec = get_native_image_decoder("SYG")
    assert dec is not None

    valid = _make_syg(2, 2, b"\x11\x22\x33" * 4)
    assert dec.probe(BinaryReader(valid)) is True
    assert probe_native_image(BinaryReader(valid)) is dec

    # Invalid signature
    assert dec.probe(BinaryReader(_make_syg(2, 2, b"\x00" * 12, signature=b"BAD!"))) is False
    # Truncated header
    assert dec.probe(BinaryReader(b"$SYG" + b"\x00" * 12)) is False
    # Zero dimensions
    assert dec.probe(BinaryReader(_make_syg(0, 2, b""))) is False
    assert dec.probe(BinaryReader(_make_syg(2, 0, b""))) is False
    # Excessive dimensions
    assert dec.probe(BinaryReader(_make_syg(MAX_IMAGE_DIM + 1, 1, b""))) is False


def test_read_meta_and_decode_bgr24_and_png() -> None:
    dec = get_native_image_decoder("SYG")
    assert dec is not None

    # 2x2 BGR24 top-down
    bgr = bytes(
        [
            10, 20, 30,     # (0,0) -> RGB (30, 20, 10)
            40, 50, 60,     # (1,0) -> RGB (60, 50, 40)
            70, 80, 90,     # (0,1) -> RGB (90, 80, 70)
            100, 110, 120,  # (1,1) -> RGB (120, 110, 100)
        ]
    )
    expected_rgb = bytes(
        [
            30, 20, 10,
            60, 50, 40,
            90, 80, 70,
            120, 110, 100,
        ]
    )
    data = _make_syg(2, 2, bgr)
    reader = BinaryReader(data)

    meta = dec.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "SYG"

    decoded = dec.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == expected_rgb

    png = encode_png(decoded)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png
    assert b"IDAT" in png
    assert b"IEND" in png


def test_read_meta_and_decode_bgra32_with_alpha_offset_and_padding() -> None:
    dec = get_native_image_decoder("SYG")
    assert dec is not None

    # 2x2 BGR24 + 4 bytes padding + 4-byte alpha plane
    bgr = bytes(
        [
            1, 2, 3,
            4, 5, 6,
            7, 8, 9,
            10, 11, 12,
        ]
    )
    padding = b"\xAA\xBB\xCC\xDD"
    alpha = bytes([255, 128, 64, 0])
    alpha_offset = len(bgr) + len(padding)
    expected_rgba = bytes(
        [
            3, 2, 1, 255,
            6, 5, 4, 128,
            9, 8, 7, 64,
            12, 11, 10, 0,
        ]
    )
    data = _make_syg(
        2,
        2,
        bgr,
        alpha_offset=alpha_offset,
        padding_before_alpha=padding,
        alpha_plane=alpha,
    )
    reader = BinaryReader(data)

    meta = dec.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "SYG"

    decoded = dec.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGBA"
    assert decoded.pixels == expected_rgba

    png = encode_png(decoded)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png
    assert b"IDAT" in png
    assert b"IEND" in png


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"$SYG" + b"\x00" * 16,  # truncated header (< 0x20)
        _make_syg(2, 2, b"\x00" * 12, signature=b"NOPE"),  # invalid signature
        _make_syg(0, 4, b""),  # zero width
        _make_syg(4, 0, b""),  # zero height
        _make_syg(MAX_IMAGE_DIM + 1, 1, b""),  # excessive width
        _make_syg(1, MAX_IMAGE_DIM + 1, b""),  # excessive height
        _make_syg(2, 2, b"\x00" * 11),  # truncated BGR24 payload
        _make_syg(2, 2, b"\x00" * 12, alpha_offset=0x1000, alpha_plane=b"\xFF" * 4),  # alpha offset OOB
        _make_syg(2, 2, b"\x00" * 12, alpha_offset=12, alpha_plane=b"\xFF" * 3),  # truncated alpha plane
    ],
)
def test_corrupt_inputs_raise_corrupt_archive_error(payload: bytes) -> None:
    dec = get_native_image_decoder("SYG")
    assert dec is not None
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(payload))
