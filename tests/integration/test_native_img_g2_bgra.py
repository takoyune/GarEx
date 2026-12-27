"""Integration tests for the pure-Python G2 BGRA image decoder."""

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
from garex.backends.native.images.g2_bgra import G2BgraImageDecoder
from garex.errors import CorruptArchiveError


def _make_bgra(
    width: int,
    height: int,
    pixels_bgra: bytes,
    *,
    signature: bytes = b"BGRA",
    layout: int = 0x08080808,
) -> bytes:
    return signature + struct.pack("<III", layout, width, height) + pixels_bgra


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("BGRA")
    assert decoder is not None
    assert isinstance(decoder, G2BgraImageDecoder)
    assert decoder.tag == "BGRA"
    assert decoder.extensions == ("argb", "arg")
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = G2BgraImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"BGRA\x08\x08\x08\x08"))  # < 16 bytes
    assert not decoder.probe(BinaryReader(_make_bgra(1, 1, b"\x00" * 4, signature=b"RGBA")))
    assert not decoder.probe(BinaryReader(_make_bgra(1, 1, b"\x00" * 4, layout=0x05060500)))


def test_invalid_signature_and_layout_raise() -> None:
    decoder = G2BgraImageDecoder()
    bad_sig = _make_bgra(1, 1, b"\x00" * 4, signature=b"NOPE")
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(bad_sig))

    bad_layout = _make_bgra(1, 1, b"\x00" * 4, layout=0x04040404)
    with pytest.raises(CorruptArchiveError, match="layout"):
        decoder.read_meta(BinaryReader(bad_layout))


def test_truncated_header_raises() -> None:
    decoder = G2BgraImageDecoder()
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"BGRA\x08\x08\x08\x08\x01\x00"))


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
    decoder = G2BgraImageDecoder()
    data = _make_bgra(width, height, b"")
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(data))


def test_truncated_pixel_data_raises() -> None:
    decoder = G2BgraImageDecoder()
    data = _make_bgra(2, 2, b"\x01\x02\x03\xff" * 3)  # expects 16 bytes, has 12
    with pytest.raises(CorruptArchiveError, match="truncated pixel data"):
        decoder.decode(BinaryReader(data))


def test_decode_synthetic_and_encode_png() -> None:
    decoder = G2BgraImageDecoder()
    # 2x2 BGRA pixels:
    # (0,0) blue  (B=255, G=0,   R=0,   A=255) -> RGBA (0,   0,   255, 255)
    # (1,0) green (B=0,   G=255, R=0,   A=128) -> RGBA (0,   255, 0,   128)
    # (0,1) red   (B=0,   G=0,   R=255, A=64)  -> RGBA (255, 0,   0,   64)
    # (1,1) white (B=200, G=150, R=100, A=0)   -> RGBA (100, 150, 200, 0)
    raw_bgra = bytes(
        [
            255, 0, 0, 255,
            0, 255, 0, 128,
            0, 0, 255, 64,
            200, 150, 100, 0,
        ]
    )
    expected_rgba = bytes(
        [
            0, 0, 255, 255,
            0, 255, 0, 128,
            255, 0, 0, 64,
            100, 150, 200, 0,
        ]
    )
    blob = _make_bgra(2, 2, raw_bgra)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "BGRA"

    img = decoder.decode(reader)
    assert img.width == 2
    assert img.height == 2
    assert img.mode == "RGBA"
    assert img.pixels == expected_rgba

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    # Parse IHDR chunk: length(4), b"IHDR"(4), data(13)
    ihdr_len, ihdr_type = struct.unpack(">I4s", png[8:16])
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (2, 2, 8, 6)

    # Verify decompressed IDAT matches filter=0 + RGBA rows
    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    scanlines = zlib.decompress(png[41 : 41 + idat_len])
    assert scanlines == (
        b"\x00" + expected_rgba[:8] + b"\x00" + expected_rgba[8:]
    )
