"""Integration tests for the pure-Python TamaSoft SUR image decoder."""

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
from garex.backends.native.images.tamasoft_sur import TamaSoftSurImageDecoder
from garex.errors import CorruptArchiveError


def _pack_lzss_literals(data: bytes) -> bytes:
    """Encode raw bytes using only LZSS literal tokens (control byte 0xFF)."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        out.append(0xFF)
        out.extend(chunk)
    return bytes(out)


def _make_sur(
    width: int,
    height: int,
    payload: bytes,
    *,
    signature: bytes = b"ESUR",
    reserved: bytes = b"\x00" * 4,
    pad: bytes = b"\x00" * 16,
) -> bytes:
    return signature + reserved + struct.pack("<II", width, height) + pad + payload


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("SUR")
    assert decoder is not None
    assert isinstance(decoder, TamaSoftSurImageDecoder)
    assert decoder.tag == "SUR"
    assert decoder.extensions == ("sur",)
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = TamaSoftSurImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"ESUR" + b"\x00" * 12))  # < 0x20 bytes
    assert not decoder.probe(BinaryReader(_make_sur(1, 1, b"", signature=b"NOPE")))
    assert not decoder.probe(BinaryReader(_make_sur(0, 1, b"")))
    assert not decoder.probe(BinaryReader(_make_sur(1, 0, b"")))
    assert not decoder.probe(BinaryReader(_make_sur(MAX_IMAGE_DIM + 1, 1, b"")))


def test_invalid_signature_raises() -> None:
    decoder = TamaSoftSurImageDecoder()
    bad_sig = _make_sur(1, 1, _pack_lzss_literals(b"\x00" * 4), signature=b"NOPE")
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(bad_sig))


def test_truncated_header_raises() -> None:
    decoder = TamaSoftSurImageDecoder()
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"ESUR\x00\x00\x00\x00\x02\x00"))
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.decode(BinaryReader(b"ESUR\x00\x00\x00\x00\x01\x00\x00\x00\x01\x00\x00\x00"))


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
    decoder = TamaSoftSurImageDecoder()
    data = _make_sur(width, height, b"")
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(data))


def test_missing_or_truncated_payload_raises() -> None:
    decoder = TamaSoftSurImageDecoder()
    with pytest.raises(CorruptArchiveError, match="missing compressed pixel payload"):
        decoder.decode(BinaryReader(_make_sur(1, 1, b"")))
    with pytest.raises(CorruptArchiveError, match="unexpected end of LZSS stream"):
        decoder.decode(BinaryReader(_make_sur(2, 1, bytes([0xFF, 1, 2, 3]))))
    # Truncated back-reference pair (only lo byte, missing hi byte)
    with pytest.raises(CorruptArchiveError, match="unexpected end of LZSS stream"):
        decoder.decode(BinaryReader(_make_sur(1, 1, bytes([0xFE, 0xFE]))))


def test_decode_synthetic_with_backref_and_encode_png() -> None:
    decoder = TamaSoftSurImageDecoder()
    # 2x2 top-down BGRA image:
    # (0,0) red:   BGRA(0,   0,   255, 255) -> RGBA(255, 0,   0,   255)
    # (1,0) red:   BGRA(0,   0,   255, 255) -> RGBA(255, 0,   0,   255)  (via LZSS backref!)
    # (0,1) green: BGRA(0,   255, 0,   128) -> RGBA(0,   255, 0,   128)
    # (1,1) blue:  BGRA(255, 0,   0,   64)  -> RGBA(0,   0,   255, 64)
    #
    # First control byte: bits 0..3 = 1 (4 literal bytes of pixel 0 written at 0xFEE..0xFF1),
    # bit 4 = 0 (backref: offset=0xFEE, count=3+1=4 -> copies pixel 0 into pixel 1),
    # bits 5..7 = 1 (3 literal bytes of pixel 2: B=0, G=255, R=0).
    offset = 0xFEE
    count_nib = 4 - 3  # 4 bytes
    lo = offset >> 4
    hi = ((offset & 0xF) << 4) | count_nib
    ctl0 = 0b111_0_1111
    payload = bytes(
        [
            ctl0,
            0, 0, 255, 255,  # pixel 0 (red)
            lo, hi,          # pixel 1 (copy pixel 0 from frame[0xFEE])
            0, 255, 0,       # pixel 2 (B, G, R)
            0xFF,            # second control byte: all literals
            128,             # pixel 2 (A)
            255, 0, 0, 64,   # pixel 3 (blue)
        ]
    )
    expected_rgba = bytes(
        [
            255, 0, 0, 255,
            255, 0, 0, 255,
            0, 255, 0, 128,
            0, 0, 255, 64,
        ]
    )
    blob = _make_sur(2, 2, payload)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "SUR"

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
