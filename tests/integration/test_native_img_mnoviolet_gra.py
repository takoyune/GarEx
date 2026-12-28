"""Integration tests for the pure-Python MnoViolet GRA native image decoder."""

from __future__ import annotations

import struct
import zlib

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    encode_png,
    get_native_image_decoder,
)
from garex.backends.native.images.mnoviolet_gra import MnoVioletGraDecoder
from garex.errors import CorruptArchiveError

_SIG_GRA = 0x00617267  # b"gra\x00"
_SIG_MAS = 0x0073616D  # b"mas\x00"
_SIG_EXT = 1


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode raw bytes as valid Okumura 1989 LZSS literal blocks."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        flag = (1 << len(chunk)) - 1
        out.append(flag)
        out.extend(chunk)
    return bytes(out)


def _build_gra_stream(
    sign: int,
    width: int,
    height: int,
    raw_pixels: bytes,
    *,
    bpp: int | None = None,
    packed_size: int | None = None,
    unpacked_size: int | None = None,
) -> bytes:
    """Construct a synthetic MnoViolet GRA/MAS image binary."""
    compressed = _lzss_encode_literals(raw_pixels)
    p_size = len(compressed) if packed_size is None else packed_size
    u_size = len(raw_pixels) if unpacked_size is None else unpacked_size
    if sign == _SIG_EXT:
        assert bpp is not None
        header = struct.pack("<IIIiii", sign, width, height, bpp, p_size, u_size)
    else:
        header = struct.pack("<IIIii", sign, width, height, p_size, u_size)
    return header + compressed


def _verify_png_bytes(png: bytes, width: int, height: int, color_type: int) -> None:
    """Assert PNG magic, valid IHDR, CRC-checked chunks, and IEND trailer."""
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    pos = 8
    chunks: list[tuple[bytes, bytes]] = []
    while pos < len(png):
        length = struct.unpack_from(">I", png, pos)[0]
        ctype = png[pos + 4 : pos + 8]
        cdata = png[pos + 8 : pos + 8 + length]
        crc_actual = struct.unpack_from(">I", png, pos + 8 + length)[0]
        crc_expected = zlib.crc32(ctype + cdata) & 0xFFFFFFFF
        assert crc_actual == crc_expected
        chunks.append((ctype, cdata))
        pos += 12 + length
    assert pos == len(png)
    assert chunks[0][0] == b"IHDR"
    w, h, bit_depth, ct, comp, flt, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
    assert (w, h, bit_depth, ct, comp, flt, interlace) == (width, height, 8, color_type, 0, 0, 0)
    assert chunks[-1][0] == b"IEND"


def test_registry_lookup() -> None:
    dec = get_native_image_decoder("GRA")
    assert dec is not None
    assert isinstance(dec, MnoVioletGraDecoder)
    assert dec.tag == "GRA"
    assert dec.aliases == ()


def test_probe_rejects_invalid_and_short_streams() -> None:
    dec = MnoVioletGraDecoder()
    assert not dec.probe(BinaryReader(b""))
    assert not dec.probe(BinaryReader(b"gra\x00\x01\x00"))
    assert not dec.probe(BinaryReader(b"XXXX" + b"\x00" * 32))
    assert not dec.probe(
        BinaryReader(struct.pack("<IIIiii", _SIG_EXT, 2, 2, 16, 10, 10))
    )
    assert not dec.probe(
        BinaryReader(struct.pack("<IIIii", _SIG_GRA, 0, 2, 10, 10))
    )


def test_read_meta_rejects_corrupt_headers() -> None:
    dec = MnoVioletGraDecoder()

    # Too short
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(b"gra\x00" + b"\x00" * 8))

    # Bad signature
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<IIIii", 0xDEADBEEF, 2, 2, 4, 16)))

    # Zero / oversized dimensions
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<IIIii", _SIG_GRA, 0, 2, 4, 16)))
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<IIIii", _SIG_GRA, 20000, 2, 4, 16)))

    # Unsupported bpp in extended header
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<IIIiii", _SIG_EXT, 2, 2, 16, 4, 16)))

    # Non-positive packed/unpacked size
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<IIIii", _SIG_GRA, 2, 2, 0, 16)))
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<IIIii", _SIG_GRA, 2, 2, 4, 0)))

    # Unpacked size smaller than stride * height
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<IIIii", _SIG_GRA, 2, 2, 4, 4)))


def test_decode_rejects_truncated_payload() -> None:
    dec = MnoVioletGraDecoder()
    # Header declares packed_size=100, stream only has 4 payload bytes
    data = struct.pack("<IIIii", _SIG_GRA, 2, 2, 100, 16) + b"\x00" * 4
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(data))


def test_decode_rejects_truncated_unpacked_output() -> None:
    dec = MnoVioletGraDecoder()
    # 2x2 RGB needs stride=8, total=16 bytes; compressed payload only yields 4 bytes
    data = _build_gra_stream(_SIG_GRA, 2, 2, b"\x01\x02\x03\x04", unpacked_size=16)
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(data))


def test_decode_24bit_gra_with_stride_padding() -> None:
    # 2x2 BGR24 -> row_bytes=6, DWORD-aligned stride=8 (2 padding bytes per row)
    # Bottom row (y=1 in top-down output): (R=10,G=20,B=30), (R=40,G=50,B=60)
    bottom_row = bytes([30, 20, 10, 60, 50, 40, 0xAA, 0xBB])
    # Top row (y=0 in top-down output): (R=70,G=80,B=90), (R=100,G=110,B=120)
    top_row = bytes([90, 80, 70, 120, 110, 100, 0xCC, 0xDD])
    raw = bottom_row + top_row
    stream = _build_gra_stream(_SIG_GRA, 2, 2, raw)

    dec = MnoVioletGraDecoder()
    assert dec.probe(BinaryReader(stream))
    meta = dec.read_meta(BinaryReader(stream))
    assert meta == ImageMeta(width=2, height=2, bpp=24, format="GRA")

    img = dec.decode(BinaryReader(stream))
    assert isinstance(img, DecodedImage)
    assert (img.width, img.height, img.mode) == (2, 2, "RGB")
    assert img.pixels == bytes([70, 80, 90, 100, 110, 120, 10, 20, 30, 40, 50, 60])
    _verify_png_bytes(encode_png(img), 2, 2, color_type=2)


def test_decode_8bit_mas_with_stride_padding() -> None:
    # 3x2 Gray8 -> row_bytes=3, DWORD-aligned stride=4 (1 padding byte per row)
    bottom_row = bytes([1, 2, 3, 0xEE])
    top_row = bytes([4, 5, 6, 0xFF])
    raw = bottom_row + top_row
    stream = _build_gra_stream(_SIG_MAS, 3, 2, raw)

    dec = MnoVioletGraDecoder()
    assert dec.probe(BinaryReader(stream))
    meta = dec.read_meta(BinaryReader(stream))
    assert meta == ImageMeta(width=3, height=2, bpp=8, format="GRA")

    img = dec.decode(BinaryReader(stream))
    assert (img.width, img.height, img.mode) == (3, 2, "L")
    assert img.pixels == bytes([4, 5, 6, 1, 2, 3])
    _verify_png_bytes(encode_png(img), 3, 2, color_type=0)


def test_decode_32bit_extended_signature() -> None:
    # 2x2 BGRA32 with sign=1, bpp=32 -> stride=8
    bottom_row = bytes([10, 20, 30, 255, 40, 50, 60, 128])
    top_row = bytes([70, 80, 90, 200, 100, 110, 120, 0])
    raw = bottom_row + top_row
    stream = _build_gra_stream(_SIG_EXT, 2, 2, raw, bpp=32)

    dec = MnoVioletGraDecoder()
    assert dec.probe(BinaryReader(stream))
    meta = dec.read_meta(BinaryReader(stream))
    assert meta == ImageMeta(width=2, height=2, bpp=32, format="GRA")

    img = dec.decode(BinaryReader(stream))
    assert (img.width, img.height, img.mode) == (2, 2, "RGBA")
    assert img.pixels == bytes(
        [90, 80, 70, 200, 120, 110, 100, 0, 30, 20, 10, 255, 60, 50, 40, 128]
    )
    _verify_png_bytes(encode_png(img), 2, 2, color_type=6)
