"""Integration tests for the pure-Python MicroVision GTX ('GPC0') image decoder."""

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
from garex.backends.native.images.microvision_gtx import MicroVisionGtxImageDecoder
from garex.errors import CorruptArchiveError


def _make_gtx_v1(
    width: int,
    height: int,
    *,
    signature: bytes = b"GPC0",
    flags: int = 0x1000,
    trailing: bytes = b"",
) -> bytes:
    header = bytearray(0x40)
    header[:4] = signature
    struct.pack_into("<H", header, 0x0C, flags)

    v1_header = bytearray(0x30)
    struct.pack_into("<HH", v1_header, 0x10, width, height)
    return bytes(header) + bytes(v1_header) + trailing


def _make_gtx_v2(
    width: int,
    height: int,
    pixels_bgra: bytes = b"",
    *,
    signature: bytes = b"GPC0",
    flags: int = 0x2000,
    marker: int = 1,
) -> bytes:
    header = bytearray(0x40)
    header[:4] = signature
    struct.pack_into("<H", header, 0x0C, flags)

    v2_header = bytearray(0x50)
    struct.pack_into("<HHH", v2_header, 0x10, width, height, marker)
    return bytes(header) + bytes(v2_header) + pixels_bgra


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("GTX")
    assert decoder is not None
    assert isinstance(decoder, MicroVisionGtxImageDecoder)
    assert decoder.tag == "GTX"
    assert decoder.extensions == ("gtx",)
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = MicroVisionGtxImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"GPC0" + b"\x00" * 0x20))  # < 0x40 bytes
    assert not decoder.probe(BinaryReader(_make_gtx_v2(1, 1, b"\x00" * 4, signature=b"NOPE")))
    assert not decoder.probe(BinaryReader(_make_gtx_v2(1, 1, b"\x00" * 4, flags=0x0000)))
    assert not decoder.probe(BinaryReader(_make_gtx_v2(1, 1, b"\x00" * 4, marker=2)))
    assert not decoder.probe(BinaryReader(_make_gtx_v2(1, 1, b"")[:0x80]))  # truncated v2 hdr
    assert not decoder.probe(BinaryReader(_make_gtx_v1(1, 1)[:0x60]))  # truncated v1 hdr


def test_invalid_signature_flags_and_marker_raise() -> None:
    decoder = MicroVisionGtxImageDecoder()

    bad_sig = _make_gtx_v2(1, 1, b"\x00" * 4, signature=b"BAD!")
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(bad_sig))

    bad_flags = _make_gtx_v2(1, 1, b"\x00" * 4, flags=0x0400)
    with pytest.raises(CorruptArchiveError, match="flags"):
        decoder.read_meta(BinaryReader(bad_flags))

    bad_marker = _make_gtx_v2(1, 1, b"\x00" * 4, marker=0)
    with pytest.raises(CorruptArchiveError, match="v2 header field"):
        decoder.read_meta(BinaryReader(bad_marker))


def test_truncated_headers_raise() -> None:
    decoder = MicroVisionGtxImageDecoder()

    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"GPC0" + b"\x00" * 0x10))

    with pytest.raises(CorruptArchiveError, match="truncated v1 header"):
        decoder.read_meta(BinaryReader(_make_gtx_v1(2, 2)[:0x58]))

    with pytest.raises(CorruptArchiveError, match="truncated v2 header"):
        decoder.read_meta(BinaryReader(_make_gtx_v2(2, 2)[:0x70]))


@pytest.mark.parametrize(
    ("width", "height"),
    [
        (0, 1),
        (1, 0),
        (0, 0),
        (MAX_IMAGE_DIM + 1, 1),
        (1, MAX_IMAGE_DIM + 1),
    ],
)
def test_invalid_dimensions_raise(width: int, height: int) -> None:
    decoder = MicroVisionGtxImageDecoder()

    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(_make_gtx_v2(width, height)))

    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(_make_gtx_v1(width, height)))


def test_truncated_pixel_data_raises() -> None:
    decoder = MicroVisionGtxImageDecoder()
    data = _make_gtx_v2(2, 2, b"\x01\x02\x03\xff" * 3)  # expects 16 bytes, has 12
    with pytest.raises(CorruptArchiveError, match="truncated pixel data"):
        decoder.decode(BinaryReader(data))


def test_v1_meta_succeeds_and_decode_not_implemented() -> None:
    decoder = MicroVisionGtxImageDecoder()
    blob = _make_gtx_v1(4, 3)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True
    meta = decoder.read_meta(reader)
    assert meta.width == 4
    assert meta.height == 3
    assert meta.bpp == 32
    assert meta.format == "GTX"

    with pytest.raises(NotImplementedError, match="v1"):
        decoder.decode(reader)


def test_decode_v2_synthetic_and_encode_png() -> None:
    decoder = MicroVisionGtxImageDecoder()
    # 2x2 BGRA pixels:
    # (0,0) blue  (B=255, G=0,   R=0,   A=255) -> RGBA (0,   0,   255, 255)
    # (1,0) green (B=0,   G=255, R=0,   A=128) -> RGBA (0,   255, 0,   128)
    # (0,1) red   (B=0,   G=0,   R=255, A=64)  -> RGBA (255, 0,   0,   64)
    # (1,1) mixed (B=200, G=150, R=100, A=0)   -> RGBA (100, 150, 200, 0)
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
    blob = _make_gtx_v2(2, 2, raw_bgra)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "GTX"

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
