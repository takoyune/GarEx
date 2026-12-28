"""Integration tests for the native Hypatia/Kogado LSG image decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.hypatia_lsg import HypatiaLsgDecoder
from garex.errors import CorruptArchiveError

_LSG_MAGIC = b"BM\x00\x00"


def _make_lsg(
    width: int,
    height: int,
    bpp: int,
    pixels: bytes,
    *,
    bitmap_size: int | None = None,
    magic: bytes = _LSG_MAGIC,
) -> bytes:
    size = len(pixels) if bitmap_size is None else bitmap_size
    return struct.pack("<4siiII", magic, size, bpp, width, height) + pixels


def _make_rgb_palette(entries: dict[int, tuple[int, int, int]]) -> bytes:
    pal = bytearray(256 * 3)
    for idx, (r, g, b) in entries.items():
        off = idx * 3
        pal[off] = r
        pal[off + 1] = g
        pal[off + 2] = b
    return bytes(pal)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("LSG")
    assert decoder is not None
    assert isinstance(decoder, HypatiaLsgDecoder)
    assert decoder.tag == "LSG"
    assert decoder.extensions == ("lsg",)


def test_probe_valid_and_invalid() -> None:
    decoder = HypatiaLsgDecoder()
    valid_8 = _make_lsg(2, 2, 8, bytes([0, 64, 128, 255]))
    valid_24 = _make_lsg(2, 1, 24, bytes([10, 20, 30, 40, 50, 60]))

    assert decoder.probe(BinaryReader(valid_8)) is True
    assert decoder.probe(BinaryReader(valid_24)) is True

    detected = probe_native_image(BinaryReader(valid_8))
    assert isinstance(detected, HypatiaLsgDecoder)

    assert decoder.probe(BinaryReader(b"")) is False
    assert decoder.probe(BinaryReader(_LSG_MAGIC)) is False
    assert decoder.probe(BinaryReader(b"BM\x36\x00" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(_make_lsg(2, 2, 32, b"\x00" * 16))) is False
    assert decoder.probe(BinaryReader(_make_lsg(0, 2, 8, b""))) is False


def test_read_meta_and_decode_8bpp_grayscale_and_png() -> None:
    width, height = 3, 2
    pixels = bytes([0, 64, 128, 192, 224, 255])
    data = _make_lsg(width, height, 8, pixels)

    decoder = HypatiaLsgDecoder()
    reader = BinaryReader(data, name="sample_gray.lsg")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 8
    assert meta.format == "LSG"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    assert decoded.pixels == pixels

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


def test_read_meta_and_decode_24bpp_bgr_to_rgb_and_png() -> None:
    width, height = 2, 2
    # BGR24 pixels
    bgr_pixels = bytes([
        0x11, 0x22, 0x33,  # -> RGB (0x33, 0x22, 0x11)
        0xAA, 0xBB, 0xCC,  # -> RGB (0xCC, 0xBB, 0xAA)
        0x00, 0x80, 0xFF,  # -> RGB (0xFF, 0x80, 0x00)
        0x01, 0x02, 0x03,  # -> RGB (0x03, 0x02, 0x01)
    ])
    expected_rgb = bytes([
        0x33, 0x22, 0x11,
        0xCC, 0xBB, 0xAA,
        0xFF, 0x80, 0x00,
        0x03, 0x02, 0x01,
    ])
    data = _make_lsg(width, height, 24, bgr_pixels)

    decoder = HypatiaLsgDecoder()
    reader = BinaryReader(data, name="sample_rgb.lsg")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 24
    assert meta.format == "LSG"

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "RGB"
    assert decoded.pixels == expected_rgb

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
    assert color_type == 2  # Truecolor RGB


def test_decode_8bpp_with_matching_pal_sidecar(tmp_path: Path) -> None:
    lsg_path = tmp_path / "sprite.lsg"
    pal_path = tmp_path / "sprite.pal"
    base_pal_path = tmp_path / "base.pal"

    lsg_path.write_bytes(_make_lsg(2, 1, 8, bytes([1, 2])))
    # Matching .pal should take precedence over base.pal
    pal_path.write_bytes(_make_rgb_palette({1: (255, 0, 128), 2: (10, 20, 30)}))
    base_pal_path.write_bytes(_make_rgb_palette({1: (1, 1, 1), 2: (2, 2, 2)}))

    decoder = HypatiaLsgDecoder()
    reader = BinaryReader.open_file(lsg_path)
    decoded = decoder.decode(reader)

    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([255, 0, 128, 10, 20, 30])


def test_decode_8bpp_with_base_pal_fallback(tmp_path: Path) -> None:
    lsg_path = tmp_path / "bg.lsg"
    base_pal_path = tmp_path / "base.pal"

    lsg_path.write_bytes(_make_lsg(2, 1, 8, bytes([3, 4])))
    base_pal_path.write_bytes(_make_rgb_palette({3: (100, 150, 200), 4: (5, 10, 15)}))

    decoder = HypatiaLsgDecoder()
    reader = BinaryReader.open_file(lsg_path)
    decoded = decoder.decode(reader)

    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([100, 150, 200, 5, 10, 15])


def test_decode_8bpp_with_truncated_pal_raises(tmp_path: Path) -> None:
    lsg_path = tmp_path / "broken.lsg"
    pal_path = tmp_path / "broken.pal"

    lsg_path.write_bytes(_make_lsg(1, 1, 8, b"\x00"))
    pal_path.write_bytes(b"\x00" * 10)

    decoder = HypatiaLsgDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader.open_file(lsg_path))


def test_decode_allows_padded_bitmap_size() -> None:
    pixels = bytes([1, 2, 3, 4])
    data = _make_lsg(2, 2, 8, pixels + b"\x00\x00\x00\x00", bitmap_size=8)

    decoder = HypatiaLsgDecoder()
    decoded = decoder.decode(BinaryReader(data, name="padded.lsg"))
    assert decoded.mode == "L"
    assert decoded.pixels == pixels


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        _LSG_MAGIC + b"\x00" * 15,  # truncated header (< 20 bytes)
        _make_lsg(2, 2, 8, b"\x00" * 4, magic=b"BAD!"),  # invalid signature
        _make_lsg(2, 2, 16, b"\x00" * 8),  # unsupported BPP
        _make_lsg(2, 2, 32, b"\x00" * 16),  # unsupported BPP
        _make_lsg(0, 4, 8, b""),  # zero width
        _make_lsg(4, 0, 8, b""),  # zero height
        _make_lsg(MAX_IMAGE_DIM + 1, 1, 8, b""),  # exceeds MAX_IMAGE_DIM
        _make_lsg(2, 2, 8, b"\x00" * 4, bitmap_size=0),  # zero bitmap size
        _make_lsg(2, 2, 8, b"\x00" * 4, bitmap_size=-4),  # negative bitmap size
        _make_lsg(2, 2, 8, b"\x00" * 4, bitmap_size=2),  # bitmap_size < width * height
        _make_lsg(2, 2, 8, b"\x00" * 2, bitmap_size=4),  # truncated pixel stream
        _make_lsg(2, 2, 24, b"\x00" * 11, bitmap_size=12),  # truncated 24bpp payload
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = HypatiaLsgDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.lsg"))
