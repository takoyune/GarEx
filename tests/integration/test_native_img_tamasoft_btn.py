"""Integration tests for the pure-Python TamaSoft BTN/SUR image decoder."""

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
from garex.backends.native.images.tamasoft_btn import TamaSoftBtnImageDecoder
from garex.errors import CorruptArchiveError


def _encode_tamasoft_lzss_literals(payload: bytes) -> bytes:
    """Encode raw bytes using only TamaSoft LZSS literal tokens."""
    out = bytearray()
    for i in range(0, len(payload), 8):
        chunk = payload[i : i + 8]
        ctl = (1 << len(chunk)) - 1
        out.append(ctl)
        out.extend(chunk)
    return bytes(out)


def _encode_tamasoft_lzss_with_match(raw: bytes) -> bytes:
    """Encode bytes using literals followed by a back-reference match.

    Requires len(raw) >= 8 and emits the first 4 bytes as literals, then
    copies `len(raw) - 4` bytes (up to 18) from ring-buffer offset 0xFEE
    when raw repeats the initial 4-byte pattern.
    """
    assert len(raw) >= 7
    assert len(raw) - 4 <= 18
    out = bytearray()
    ctl = 0b00001111  # 4 literals (bits 0..3), 1 back-ref (bit 4)
    out.append(ctl)
    out.extend(raw[:4])
    offset = 0xFEE
    length = len(raw) - 4
    lo = (offset >> 4) & 0xFF
    hi = ((offset & 0x0F) << 4) | ((length - 3) & 0x0F)
    out.extend((lo, hi))
    return bytes(out)


def _make_btn_sur(
    width: int,
    height: int,
    compressed_pixels: bytes,
    *,
    btn_sig: bytes = b"EBTN",
    count: int = 2,
    sur_sig: bytes = b"ESUR",
    sur_pad: bytes = b"\x00" * 16,
) -> bytes:
    btn_header = btn_sig + struct.pack("<i", count) + b"\x00" * 0x28
    table = b"\x00" * (max(0, count) * 4)
    sur_header = sur_sig + struct.pack("<III", 0, width, height) + sur_pad
    return btn_header + table + sur_header + compressed_pixels


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("BTN/SUR")
    assert decoder is not None
    assert isinstance(decoder, TamaSoftBtnImageDecoder)
    assert decoder.tag == "BTN/SUR"
    assert decoder.extensions == ("btn",)
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = TamaSoftBtnImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"EBTN\x00\x00\x00\x00"))
    assert not decoder.probe(
        BinaryReader(_make_btn_sur(1, 1, b"", btn_sig=b"NOPE"))
    )
    assert not decoder.probe(
        BinaryReader(_make_btn_sur(1, 1, b"", count=-1))
    )
    assert not decoder.probe(
        BinaryReader(_make_btn_sur(1, 1, b"", sur_sig=b"NOPE"))
    )
    # Offset points past EOF
    assert not decoder.probe(
        BinaryReader(b"EBTN" + struct.pack("<i", 100) + b"\x00" * 0x40)
    )


def test_invalid_signature_and_bounds_raise() -> None:
    decoder = TamaSoftBtnImageDecoder()
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"EBTN\x00\x00"))

    with pytest.raises(CorruptArchiveError, match="invalid signature"):
        decoder.read_meta(BinaryReader(_make_btn_sur(1, 1, b"", btn_sig=b"XXXX")))

    with pytest.raises(CorruptArchiveError, match="negative entry count"):
        decoder.read_meta(BinaryReader(_make_btn_sur(1, 1, b"", count=-3)))

    with pytest.raises(CorruptArchiveError, match="out of bounds"):
        decoder.read_meta(
            BinaryReader(b"EBTN" + struct.pack("<i", 50) + b"\x00" * 0x40)
        )

    with pytest.raises(CorruptArchiveError, match="embedded SUR signature"):
        decoder.read_meta(BinaryReader(_make_btn_sur(1, 1, b"", sur_sig=b"BAD!")))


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
    decoder = TamaSoftBtnImageDecoder()
    blob = _make_btn_sur(width, height, b"")
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(blob))


def test_truncated_sur_header_and_lzss_stream_raise() -> None:
    decoder = TamaSoftBtnImageDecoder()
    # Only 16-byte SUR meta present, missing the remaining 16 bytes before 0x20
    short_sur = _make_btn_sur(1, 1, b"", sur_pad=b"")
    with pytest.raises(CorruptArchiveError, match="truncated embedded SUR header"):
        decoder.decode(BinaryReader(short_sur))

    # Empty LZSS stream
    empty_lzss = _make_btn_sur(2, 2, b"")
    with pytest.raises(CorruptArchiveError, match="control byte"):
        decoder.decode(BinaryReader(empty_lzss))

    # Truncated literal
    trunc_lit = _make_btn_sur(2, 2, bytes([0xFF, 0x01, 0x02]))
    with pytest.raises(CorruptArchiveError, match="literal byte"):
        decoder.decode(BinaryReader(trunc_lit))

    # Truncated back-reference pair
    trunc_ref = _make_btn_sur(2, 2, bytes([0x00, 0xFE]))
    with pytest.raises(CorruptArchiveError, match="match pair"):
        decoder.decode(BinaryReader(trunc_ref))


def test_decode_literals_and_encode_png() -> None:
    decoder = TamaSoftBtnImageDecoder()
    raw_bgra = bytes(
        [
            255, 0, 0, 255,     # blue
            0, 255, 0, 128,     # green
            0, 0, 255, 64,      # red
            200, 150, 100, 0,   # custom alpha=0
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
    blob = _make_btn_sur(2, 2, _encode_tamasoft_lzss_literals(raw_bgra), count=3)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "BTN/SUR"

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


def test_decode_lzss_backreference_matches_custom_offset_encoding() -> None:
    decoder = TamaSoftBtnImageDecoder()
    # 2x2 image of identical BGRA pixel (B=10, G=20, R=30, A=40) -> 16 bytes
    # First 4 bytes literal, next 12 bytes copied via back-ref at offset 0xFEE.
    pixel_bgra = bytes([10, 20, 30, 40])
    raw_bgra = pixel_bgra * 4
    expected_rgba = bytes([30, 20, 10, 40]) * 4
    compressed = _encode_tamasoft_lzss_with_match(raw_bgra)
    blob = _make_btn_sur(2, 2, compressed, count=0)

    img = decoder.decode(BinaryReader(blob))
    assert img.width == 2
    assert img.height == 2
    assert img.mode == "RGBA"
    assert img.pixels == expected_rgba

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
