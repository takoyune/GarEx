"""Integration tests for the pure-Python Seraphim CP3 image decoder."""

from __future__ import annotations

import struct
import zlib

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    encode_png,
    get_native_image_decoder,
)
from garex.backends.native.images.seraphim_cp3 import SeraphimCp3ImageDecoder
from garex.errors import CorruptArchiveError


def _make_cp3(
    width: int,
    height: int,
    pixels_bottom_up_bgra: bytes,
    *,
    signature: bytes = b"CP3X",
    reserved: bytes | None = None,
) -> bytes:
    header_reserved = b"\x00" * 0x30 if reserved is None else reserved
    assert len(header_reserved) == 0x30
    return (
        signature
        + header_reserved
        + struct.pack("<II", width, height)
        + pixels_bottom_up_bgra
    )


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("CP3")
    assert decoder is not None
    assert isinstance(decoder, SeraphimCp3ImageDecoder)
    assert decoder.tag == "CP3"
    assert decoder.extensions == ("cp3",)
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = SeraphimCp3ImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"CP3X" + b"\x00" * 0x37))  # < 0x3C bytes
    assert not decoder.probe(
        BinaryReader(_make_cp3(1, 1, b"\x00" * 4, signature=b"CP3Y"))
    )
    assert not decoder.probe(BinaryReader(_make_cp3(0, 1, b"")))
    assert not decoder.probe(BinaryReader(_make_cp3(1, 0, b"")))


def test_invalid_signature_raises() -> None:
    decoder = SeraphimCp3ImageDecoder()
    bad_sig = _make_cp3(1, 1, b"\x00" * 4, signature=b"NOPE")
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(bad_sig))


def test_truncated_header_raises() -> None:
    decoder = SeraphimCp3ImageDecoder()
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"CP3X" + b"\x00" * 0x20))


@pytest.mark.parametrize(
    ("width", "height"),
    [
        (0, 1),
        (1, 0),
        (0, 0),
        (MAX_IMAGE_DIM + 1, 1),
        (1, MAX_IMAGE_DIM + 1),
        (10_000, 10_000),
    ],
)
def test_invalid_dimensions_raise(width: int, height: int) -> None:
    decoder = SeraphimCp3ImageDecoder()
    data = _make_cp3(width, height, b"")
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(data))


def test_truncated_pixel_data_raises() -> None:
    decoder = SeraphimCp3ImageDecoder()
    data = _make_cp3(2, 2, b"\x01\x02\x03\xff" * 3)  # expects 16 bytes, has 12
    with pytest.raises(CorruptArchiveError, match="truncated pixel data"):
        decoder.decode(BinaryReader(data))


def test_decode_synthetic_and_encode_png() -> None:
    decoder = SeraphimCp3ImageDecoder()
    # Top-down intended image (2x2):
    # Row 0 (top):    (0,0) blue  RGBA(0,   0,   255, 255) | (1,0) green RGBA(0,   255, 0,   128)
    # Row 1 (bottom): (0,1) red   RGBA(255, 0,   0,   64)  | (1,1) gray  RGBA(100, 150, 200, 0)
    # Stored bottom-up in BGRA32:
    bottom_up_bgra = bytes(
        [
            # File row 0 -> image row 1 (bottom)
            0, 0, 255, 64,
            200, 150, 100, 0,
            # File row 1 -> image row 0 (top)
            255, 0, 0, 255,
            0, 255, 0, 128,
        ]
    )
    expected_rgba = bytes(
        [
            # Image row 0 (top)
            0, 0, 255, 255,
            0, 255, 0, 128,
            # Image row 1 (bottom)
            255, 0, 0, 64,
            100, 150, 200, 0,
        ]
    )
    blob = _make_cp3(2, 2, bottom_up_bgra, reserved=bytes(range(0x30)))
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "CP3"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    img = decoder.decode(reader)
    assert img.width == 2
    assert img.height == 2
    assert img.mode == "RGBA"
    assert img.pixels == expected_rgba

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type = struct.unpack(">I4s", png[8:16])
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (2, 2, 8, 6)

    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    scanlines = zlib.decompress(png[41 : 41 + idat_len])
    assert scanlines == (
        b"\x00" + expected_rgba[:8] + b"\x00" + expected_rgba[8:]
    )
