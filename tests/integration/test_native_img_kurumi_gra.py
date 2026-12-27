"""Integration tests for the native Kurumi Virgin Snow GRA/VS image decoder."""

from __future__ import annotations

import struct
import zlib

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.kurumi_gra import KurumiGraDecoder
from garex.errors import CorruptArchiveError

_GRA_HEADER = b"Virgin Snow Compressed Data 1.0\x00"


def _encrypt_xor(data: bytes) -> bytes:
    out = bytearray(data)
    for i in range(len(out)):
        out[i] ^= 0x5A if (i % 2 == 0) else 0xA5
    return bytes(out)


def _wrap_gra(bmp_bytes: bytes) -> bytes:
    return _GRA_HEADER + _encrypt_xor(zlib.compress(bmp_bytes))


def _make_bmp_info(
    width: int,
    height: int,
    bpp: int,
    rows: list[bytes],
    *,
    palette: bytes = b"",
    compression: int = 0,
    colors_used: int = 0,
    top_down: bool = False,
) -> bytes:
    dib_size = 40
    pixel_offset = 14 + dib_size + len(palette)
    pixel_data = bytearray()
    ordered_rows = rows if top_down else list(reversed(rows))
    for row in ordered_rows:
        pad = (4 - (len(row) % 4)) % 4
        pixel_data.extend(row)
        pixel_data.extend(b"\x00" * pad)
    total_size = pixel_offset + len(pixel_data)
    file_header = struct.pack("<2sIHHI", b"BM", total_size, 0, 0, pixel_offset)
    signed_height = -height if top_down else height
    dib_header = struct.pack(
        "<IiiHHIIiiII",
        dib_size,
        width,
        signed_height,
        1,
        bpp,
        compression,
        len(pixel_data),
        0,
        0,
        colors_used,
        0,
    )
    return file_header + dib_header + palette + bytes(pixel_data)


def _verify_png(
    png_bytes: bytes, expected_width: int, expected_height: int, expected_color_type: int
) -> None:
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    pos = 8
    chunks: dict[bytes, bytes] = {}
    while pos < len(png_bytes):
        length = struct.unpack_from(">I", png_bytes, pos)[0]
        chunk_type = png_bytes[pos + 4 : pos + 8]
        data = png_bytes[pos + 8 : pos + 8 + length]
        crc = struct.unpack_from(">I", png_bytes, pos + 8 + length)[0]
        expected_crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        assert crc == expected_crc
        chunks[chunk_type] = data
        pos += 12 + length
    assert pos == len(png_bytes)
    assert b"IHDR" in chunks and b"IDAT" in chunks and b"IEND" in chunks
    w, h, bit_depth, color_type, comp, filt, interlace = struct.unpack(
        ">IIBBBBB", chunks[b"IHDR"]
    )
    assert (w, h, bit_depth, color_type, comp, filt, interlace) == (
        expected_width,
        expected_height,
        8,
        expected_color_type,
        0,
        0,
        0,
    )


def test_registry_and_metadata() -> None:
    dec = get_native_image_decoder("GRA/VS")
    assert isinstance(dec, KurumiGraDecoder)
    assert dec.tag == "GRA/VS"
    assert dec.extensions == ("gra",)
    assert dec.aliases == ()


def test_probe_valid_and_invalid() -> None:
    dec = KurumiGraDecoder()
    bmp = _make_bmp_info(1, 1, 24, [b"\x00\x00\xff"])
    raw = _wrap_gra(bmp)

    assert dec.probe(BinaryReader(raw)) is True
    assert isinstance(probe_native_image(BinaryReader(raw)), KurumiGraDecoder)

    # Wrong signature
    assert dec.probe(BinaryReader(b"Not a Virgin Snow header here!!\x00" + b"\x00" * 8)) is False
    # Too short / header only (no payload)
    assert dec.probe(BinaryReader(_GRA_HEADER[:16])) is False
    assert dec.probe(BinaryReader(_GRA_HEADER)) is False


def test_corrupt_header_zlib_and_dimensions() -> None:
    dec = KurumiGraDecoder()

    # Too short
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_GRA_HEADER[:10]))

    # Invalid signature
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(b"BAD!" + b"\x00" * 40))

    # Missing payload
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_GRA_HEADER))

    # Invalid zlib stream
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_GRA_HEADER + _encrypt_xor(b"not-zlib")))

    # Valid zlib but not a BMP
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_wrap_gra(b"PNGDATA" * 8)))

    # Zero dimensions
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_wrap_gra(_make_bmp_info(0, 2, 24, []))))
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_wrap_gra(_make_bmp_info(2, 0, 24, []))))

    # Dimension over MAX_IMAGE_DIM
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(
            BinaryReader(_wrap_gra(_make_bmp_info(MAX_IMAGE_DIM + 1, 1, 24, [])))
        )

    # Truncated pixel buffer
    bmp_ok = _make_bmp_info(2, 2, 24, [b"\x00\x00\xff\x00\xff\x00", b"\xff\x00\x00\x10\x20\x30"])
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(_wrap_gra(bmp_ok[:-4])))

    # Unsupported compression
    bmp_rle = _make_bmp_info(2, 2, 24, [b"\x00" * 6, b"\x00" * 6], compression=1)
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(_wrap_gra(bmp_rle)))


def test_decode_24bit_bottom_up_odd_width_and_encode_png() -> None:
    # 3x2 image (odd width tests 4-byte row padding)
    # Row 0 (top):    Red,   Green, Blue
    # Row 1 (bottom): White, Black, Gray(30,20,10)
    rows_bgr = [
        bytes([0, 0, 255, 0, 255, 0, 255, 0, 0]),
        bytes([255, 255, 255, 0, 0, 0, 10, 20, 30]),
    ]
    expected_rgb = bytes(
        [
            255, 0, 0, 0, 255, 0, 0, 0, 255,
            255, 255, 255, 0, 0, 0, 30, 20, 10,
        ]
    )
    raw = _wrap_gra(_make_bmp_info(3, 2, 24, rows_bgr, top_down=False))
    dec = KurumiGraDecoder()
    reader = BinaryReader(raw)

    meta = dec.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (3, 2, 24, "GRA/VS")

    img = dec.decode(reader)
    assert (img.width, img.height, img.mode) == (3, 2, "RGB")
    assert img.pixels == expected_rgb

    _verify_png(encode_png(img), 3, 2, 2)


def test_decode_32bit_top_down_and_encode_png() -> None:
    rows_bgra = [
        bytes([0, 0, 255, 255, 0, 255, 0, 128]),
        bytes([255, 0, 0, 64, 10, 20, 30, 0]),
    ]
    expected_rgba = bytes(
        [
            255, 0, 0, 255, 0, 255, 0, 128,
            0, 0, 255, 64, 30, 20, 10, 0,
        ]
    )
    raw = _wrap_gra(_make_bmp_info(2, 2, 32, rows_bgra, top_down=True))
    dec = KurumiGraDecoder()
    reader = BinaryReader(raw)

    meta = dec.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 32, "GRA/VS")

    img = dec.decode(reader)
    assert (img.width, img.height, img.mode) == (2, 2, "RGBA")
    assert img.pixels == expected_rgba

    _verify_png(encode_png(img), 2, 2, 6)


def test_decode_8bit_paletted_bmp() -> None:
    palette_bgra = bytes(
        [
            0, 0, 255, 0,    # 0 -> Red
            0, 255, 0, 0,    # 1 -> Green
            255, 0, 0, 0,    # 2 -> Blue
            255, 255, 255, 0,  # 3 -> White
        ]
    )
    rows = [bytes([0, 1]), bytes([2, 3])]
    bmp = _make_bmp_info(2, 2, 8, rows, palette=palette_bgra, colors_used=4)
    raw = _wrap_gra(bmp)
    dec = KurumiGraDecoder()
    img = dec.decode(BinaryReader(raw))

    assert (img.width, img.height, img.mode) == (2, 2, "RGB")
    assert img.pixels == bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255])
    _verify_png(encode_png(img), 2, 2, 2)
