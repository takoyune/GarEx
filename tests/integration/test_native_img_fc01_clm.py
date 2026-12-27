"""Integration tests for the pure-Python FC01 CLM image decoder."""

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
from garex.backends.native.images.fc01_clm import Fc01ClmImageDecoder
from garex.errors import CorruptArchiveError


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode raw bytes using FC01 modified LZSS with literal-only blocks."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _lzss_encode_with_backref(data: bytes) -> bytes:
    """Encode raw bytes using FC01 modified LZSS with a 4-byte backref check."""
    # Emit first 4 bytes as literals, then repeat them via back-reference
    # at frame offset 0xFEE with count = 4 -> word = ((4 - 3) << 12) | 0xFEE.
    if len(data) == 8 and data[:4] == data[4:8]:
        ctl = 0x0F  # bits 0..3 literals, bit 4 backref
        word = ((4 - 3) << 12) | 0xFEE
        return bytes([ctl]) + data[:4] + struct.pack("<H", word)
    return _lzss_encode_literals(data)


def _make_clm(
    width: int,
    height: int,
    bpp: int,
    payload: bytes,
    *,
    signature: bytes = b"CLM ",
    version: bytes = b"1.00",
    data_offset: int = 0x40,
    unpacked_size: int | None = None,
    palette_bgrx: bytes = b"",
) -> bytes:
    if unpacked_size is None:
        unpacked_size = width * height * (bpp // 8)
    header = bytearray(0x40)
    header[0:4] = signature
    header[4:8] = version
    struct.pack_into("<I", header, 0x10, data_offset)
    struct.pack_into("<II", header, 0x1C, width, height)
    struct.pack_into("<ii", header, 0x24, bpp, unpacked_size)
    padding = b"\x00" * max(0, data_offset - 0x40)
    return bytes(header) + padding + palette_bgrx + payload


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("CLM")
    assert decoder is not None
    assert isinstance(decoder, Fc01ClmImageDecoder)
    assert decoder.tag == "CLM"
    assert decoder.extensions == ("clm",)
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = Fc01ClmImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"CLM 1.00"))  # < 0x40 bytes
    assert not decoder.probe(BinaryReader(_make_clm(1, 1, 24, b"\x01\x00\x00\x00", signature=b"NOPE")))
    assert not decoder.probe(BinaryReader(_make_clm(1, 1, 24, b"\x01\x00\x00\x00", version=b"2.00")))
    assert not decoder.probe(BinaryReader(_make_clm(1, 1, 24, b"\x01\x00\x00\x00", data_offset=0x20)))


def test_invalid_signature_version_offset_raise() -> None:
    decoder = Fc01ClmImageDecoder()

    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(_make_clm(1, 1, 24, b"\x07\x00\x00\x00", signature=b"BAD!")))

    with pytest.raises(CorruptArchiveError, match="version"):
        decoder.read_meta(BinaryReader(_make_clm(1, 1, 24, b"\x07\x00\x00\x00", version=b"0.99")))

    with pytest.raises(CorruptArchiveError, match="data offset"):
        decoder.read_meta(BinaryReader(_make_clm(1, 1, 24, b"\x07\x00\x00\x00", data_offset=0x3F)))

    with pytest.raises(CorruptArchiveError, match="beyond stream"):
        decoder.read_meta(BinaryReader(_make_clm(1, 1, 24, b"", data_offset=0x100)[:0x40]))


def test_truncated_header_raises() -> None:
    decoder = Fc01ClmImageDecoder()
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"CLM 1.00" + b"\x00" * 16))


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
    decoder = Fc01ClmImageDecoder()
    data = _make_clm(width, height, 24, b"", unpacked_size=16)
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(data))


def test_unsupported_bpp_and_bad_unpacked_size_raise() -> None:
    decoder = Fc01ClmImageDecoder()
    with pytest.raises(CorruptArchiveError, match="color depth"):
        decoder.read_meta(BinaryReader(_make_clm(2, 2, 16, b"\x00")))

    with pytest.raises(CorruptArchiveError, match="unpacked size"):
        decoder.read_meta(BinaryReader(_make_clm(2, 2, 24, b"\x00", unpacked_size=0)))

    with pytest.raises(CorruptArchiveError, match="unpacked size"):
        decoder.read_meta(BinaryReader(_make_clm(2, 2, 24, b"\x00", unpacked_size=4)))


def test_truncated_palette_and_payload_raise() -> None:
    decoder = Fc01ClmImageDecoder()
    short_pal = _make_clm(2, 2, 8, b"\x01\x00", palette_bgrx=b"\x00" * 100)
    with pytest.raises(CorruptArchiveError, match="palette"):
        decoder.decode(BinaryReader(short_pal))

    no_payload = _make_clm(2, 2, 24, b"")
    with pytest.raises(CorruptArchiveError, match="missing compressed"):
        decoder.decode(BinaryReader(no_payload))

    short_decompressed = _make_clm(2, 2, 24, _lzss_encode_literals(b"\x01\x02\x03"))
    with pytest.raises(CorruptArchiveError, match="too short"):
        decoder.decode(BinaryReader(short_decompressed))


def test_decode_24bpp_and_encode_png() -> None:
    decoder = Fc01ClmImageDecoder()
    # 2x2 BGR24 pixels:
    # (0,0) blue  -> RGB (0, 0, 255)
    # (1,0) green -> RGB (0, 255, 0)
    # (0,1) red   -> RGB (255, 0, 0)
    # (1,1) gray  -> RGB (100, 150, 200)
    raw_bgr = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 200, 150, 100])
    expected_rgb = bytes([0, 0, 255, 0, 255, 0, 255, 0, 0, 100, 150, 200])

    blob = _make_clm(2, 2, 24, _lzss_encode_literals(raw_bgr))
    reader = BinaryReader(blob)
    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 24, "CLM")

    img = decoder.decode(reader)
    assert (img.width, img.height, img.mode) == (2, 2, "RGB")
    assert img.pixels == expected_rgb

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type = struct.unpack(">I4s", png[8:16])
    assert (ihdr_len, ihdr_type) == (13, b"IHDR")
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (2, 2, 8, 2)
    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    scanlines = zlib.decompress(png[41 : 41 + idat_len])
    assert scanlines == b"\x00" + expected_rgb[:6] + b"\x00" + expected_rgb[6:]


def test_decode_8bpp_indexed_with_palette_and_backref() -> None:
    decoder = Fc01ClmImageDecoder()
    palette = bytearray(256 * 4)
    # B, G, R, X
    palette[0:4] = bytes([0, 0, 255, 0])     # idx 0 -> RGB (255, 0, 0)
    palette[4:8] = bytes([0, 255, 0, 128])   # idx 1 -> RGB (0, 255, 0)
    palette[8:12] = bytes([255, 0, 0, 64])   # idx 2 -> RGB (0, 0, 255)
    palette[12:16] = bytes([50, 100, 150, 0])  # idx 3 -> RGB (150, 100, 50)

    # 4x2 = 8 indices, second row repeats first row to exercise LZSS back-reference
    indices = bytes([0, 1, 2, 3, 0, 1, 2, 3])
    payload = _lzss_encode_with_backref(indices)
    blob = _make_clm(4, 2, 8, payload, palette_bgrx=bytes(palette), data_offset=0x60)

    reader = BinaryReader(blob)
    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (4, 2, 8, "CLM")

    img = decoder.decode(reader)
    row = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 150, 100, 50])
    assert (img.width, img.height, img.mode) == (4, 2, "RGB")
    assert img.pixels == row + row


def test_decode_32bpp_bgr32_forces_opaque_alpha() -> None:
    decoder = Fc01ClmImageDecoder()
    # B, G, R, unused(0x11 / 0x00) -> RGBA with A=0xFF
    raw_bgrx = bytes([255, 0, 0, 0x11, 0, 128, 255, 0x00])
    expected_rgba = bytes([0, 0, 255, 0xFF, 255, 128, 0, 0xFF])
    blob = _make_clm(2, 1, 32, _lzss_encode_literals(raw_bgrx))

    reader = BinaryReader(blob)
    img = decoder.decode(reader)
    assert (img.width, img.height, img.mode) == (2, 1, "RGBA")
    assert img.pixels == expected_rgba
