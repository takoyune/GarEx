"""Integration tests for the native Silky GRD image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.silky_grd import SilkyGrdDecoder
from garex.errors import CorruptArchiveError


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode raw bytes using all-literal Okumura LZSS flag bytes."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _wrap_grd(bmp_bytes: bytes, *, signature: bytes = b"CMP_") -> bytes:
    """Wrap BMP bytes in a synthetic Silky GRD container."""
    return signature + b"\x00" * 8 + _lzss_encode_literals(bmp_bytes)


def _build_bmp_24(width: int, height: int, rows_rgb: list[list[tuple[int, int, int]]], *, top_down: bool = False) -> bytes:
    stride = ((width * 3 + 3) // 4) * 4
    pixel_data = bytearray()
    ordered = rows_rgb if top_down else list(reversed(rows_rgb))
    for row in ordered:
        for r, g, b in row:
            pixel_data.extend((b, g, r))
        pixel_data.extend(b"\x00" * (stride - width * 3))
    data_offset = 14 + 40
    file_size = data_offset + len(pixel_data)
    header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, data_offset)
    dib = struct.pack(
        "<IiiHHIIiiII",
        40,
        width,
        -height if top_down else height,
        1,
        24,
        0,
        len(pixel_data),
        0,
        0,
        0,
        0,
    )
    return header + dib + bytes(pixel_data)


def _build_bmp_32(width: int, height: int, rows_rgba: list[list[tuple[int, int, int, int]]], *, top_down: bool = False) -> bytes:
    pixel_data = bytearray()
    ordered = rows_rgba if top_down else list(reversed(rows_rgba))
    for row in ordered:
        for r, g, b, a in row:
            pixel_data.extend((b, g, r, a))
    data_offset = 14 + 40
    file_size = data_offset + len(pixel_data)
    header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, data_offset)
    dib = struct.pack(
        "<IiiHHIIiiII",
        40,
        width,
        -height if top_down else height,
        1,
        32,
        0,
        len(pixel_data),
        0,
        0,
        0,
        0,
    )
    return header + dib + bytes(pixel_data)


def _build_bmp_8(
    width: int,
    height: int,
    palette_rgba: list[tuple[int, int, int, int]],
    rows_idx: list[list[int]],
) -> bytes:
    stride = (width + 3) & ~3
    pixel_data = bytearray()
    for row in reversed(rows_idx):
        pixel_data.extend(row)
        pixel_data.extend(b"\x00" * (stride - width))
    pal_bytes = bytearray()
    for r, g, b, a in palette_rgba:
        pal_bytes.extend((b, g, r, a))
    data_offset = 14 + 40 + len(pal_bytes)
    file_size = data_offset + len(pixel_data)
    header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, data_offset)
    dib = struct.pack(
        "<IiiHHIIiiII",
        40,
        width,
        height,
        1,
        8,
        0,
        len(pixel_data),
        0,
        0,
        len(palette_rgba),
        0,
    )
    return header + dib + bytes(pal_bytes) + bytes(pixel_data)


def test_registry_and_probe() -> None:
    dec = get_native_image_decoder("GRD")
    assert isinstance(dec, SilkyGrdDecoder)
    assert dec.tag == "GRD"
    assert ".grd" in dec.extensions

    sample = _wrap_grd(_build_bmp_24(1, 1, [[(10, 20, 30)]]))
    assert dec.probe(BinaryReader(sample))
    assert isinstance(probe_native_image(BinaryReader(sample)), SilkyGrdDecoder)
    assert not dec.probe(BinaryReader(b"NOPE" + b"\x00" * 16))
    assert not dec.probe(BinaryReader(b"CMP_"))


def test_invalid_signature_and_corrupt_headers() -> None:
    dec = SilkyGrdDecoder()

    # Invalid signature
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(b"BAD!" + b"\x00" * 16))

    # Truncated header
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(b"CMP_1234"))

    # Empty compressed payload
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(b"CMP_" + b"\x00" * 8))

    # Decompressed payload is not BMP
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_wrap_grd(b"XX" + b"\x00" * 52)))

    # Invalid dimensions (0x0)
    bad_dim_bmp = struct.pack("<2sIHHI", b"BM", 54, 0, 0, 54) + struct.pack(
        "<IiiHHIIiiII", 40, 0, 0, 1, 24, 0, 0, 0, 0, 0, 0
    )
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_wrap_grd(bad_dim_bmp)))

    # Excessive dimensions (> MAX_IMAGE_DIM)
    huge_bmp = struct.pack("<2sIHHI", b"BM", 54, 0, 0, 54) + struct.pack(
        "<IiiHHIIiiII", 40, 20000, 10, 1, 24, 0, 0, 0, 0, 0, 0
    )
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_wrap_grd(huge_bmp)))

    # Truncated pixel data
    trunc_bmp = _build_bmp_24(2, 2, [[(1, 2, 3), (4, 5, 6)], [(7, 8, 9), (10, 11, 12)]])[:-4]
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(_wrap_grd(trunc_bmp)))

    # Unsupported compression type (BI_RLE8 = 1)
    rle_bmp = struct.pack("<2sIHHI", b"BM", 54, 0, 0, 54) + struct.pack(
        "<IiiHHIIiiII", 40, 2, 2, 1, 8, 1, 0, 0, 0, 0, 0
    )
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(_wrap_grd(rle_bmp)))


def test_decode_24bpp_padded_and_encode_png() -> None:
    rows = [
        [(255, 0, 0), (0, 255, 0), (0, 0, 255)],
        [(10, 20, 30), (40, 50, 60), (70, 80, 90)],
    ]
    grd = _wrap_grd(_build_bmp_24(3, 2, rows, top_down=False))
    dec = SilkyGrdDecoder()

    meta = dec.read_meta(BinaryReader(grd))
    assert (meta.width, meta.height, meta.bpp, meta.format) == (3, 2, 24, "GRD")

    img = dec.decode(BinaryReader(grd))
    assert (img.width, img.height, img.mode) == (3, 2, "RGB")
    expected = bytes(c for row in rows for px in row for c in px)
    assert img.pixels == expected

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png and b"IEND" in png


def test_decode_32bpp_with_alpha_and_bgrx() -> None:
    rows_alpha = [[(200, 100, 50, 128), (10, 20, 30, 255)]]
    dec = SilkyGrdDecoder()
    img = dec.decode(BinaryReader(_wrap_grd(_build_bmp_32(2, 1, rows_alpha, top_down=True))))
    assert img.mode == "RGBA"
    assert img.pixels == bytes([200, 100, 50, 128, 10, 20, 30, 255])

    # All-zero alpha in 32bpp BMP is forced opaque
    rows_bgrx = [[(200, 100, 50, 0), (10, 20, 30, 0)]]
    img2 = dec.decode(BinaryReader(_wrap_grd(_build_bmp_32(2, 1, rows_bgrx))))
    assert img2.mode == "RGBA"
    assert img2.pixels == bytes([200, 100, 50, 255, 10, 20, 30, 255])


def test_decode_8bpp_indexed() -> None:
    palette = [(255, 0, 0, 0), (0, 255, 0, 0), (0, 0, 255, 0)]
    rows = [[0, 1], [2, 0]]
    grd = _wrap_grd(_build_bmp_8(2, 2, palette, rows))
    dec = SilkyGrdDecoder()

    meta = dec.read_meta(BinaryReader(grd))
    assert (meta.width, meta.height, meta.bpp) == (2, 2, 8)

    img = dec.decode(BinaryReader(grd))
    assert img.mode == "RGB"
    assert img.pixels == bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 0, 0])
