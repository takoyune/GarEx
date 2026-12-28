"""Integration tests for the native Interheart BMP/RLE image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.interheart_bmprle import InterheartBmpRleDecoder
from garex.errors import CorruptArchiveError


def _make_bmp_header(
    width: int,
    height: int,
    *,
    bpp: int = 24,
    header_size: int = 54,
    unpacked_size: int | None = None,
    bmp_magic: bytes = b"BM",
) -> bytes:
    stride = (width * 3 + 3) & ~3
    if unpacked_size is None:
        unpacked_size = header_size + stride * height
    file_header = struct.pack(
        "<2sIHHI",
        bmp_magic,
        unpacked_size & 0xFFFFFFFF,
        0,
        0,
        header_size & 0xFFFFFFFF,
    )
    info_header = struct.pack(
        "<IIIHHIIIIII",
        40,
        width & 0xFFFFFFFF,
        height & 0xFFFFFFFF,
        1,
        bpp & 0xFFFF,
        0,
        (stride * height) & 0xFFFFFFFF,
        0,
        0,
        0,
        0,
    )
    header = file_header + info_header
    if header_size > len(header):
        header += b"\x00" * (header_size - len(header))
    return header[:header_size]


def _encode_bmprle_pixels(raw_bgr_payload: bytes) -> bytes:
    """Encode raw BGR pixel bytes (multiple of 3) into BMP24RLE RGB-triplet stream."""
    triplets = [
        (raw_bgr_payload[i + 2], raw_bgr_payload[i + 1], raw_bgr_payload[i])
        for i in range(0, len(raw_bgr_payload), 3)
    ]
    out = bytearray()
    i = 0
    n = len(triplets)
    while i < n:
        t = triplets[i]
        run = 1
        while i + run < n and triplets[i + run] == t and run < 65537:
            run += 1
        if run == 1:
            out.extend(t)
        else:
            out.extend(t)
            out.extend(t)
            out.extend(struct.pack("<H", run - 2))
        i += run
    return bytes(out)


def _build_bmprle_from_rows(rows: list[list[tuple[int, int, int]]]) -> bytes:
    """Build a synthetic BMP24RLE file from top-down RGB rows."""
    height = len(rows)
    width = len(rows[0]) if height else 0
    stride = (width * 3 + 3) & ~3
    raw_bgr = bytearray()
    # Bottom-up row order for BMP
    for y in range(height - 1, -1, -1):
        row = rows[y]
        for r, g, b in row:
            raw_bgr.extend((b, g, r))
        pad = stride - width * 3
        if pad:
            raw_bgr.extend(b"\x00" * pad)

    # Pad to multiple of 3 if needed so every triplet encodes cleanly
    remainder = len(raw_bgr) % 3
    if remainder:
        raw_bgr.extend(b"\x00" * (3 - remainder))

    header_size = 54
    unpacked_size = header_size + stride * height
    bmp_header = _make_bmp_header(
        width,
        height,
        bpp=24,
        header_size=header_size,
        unpacked_size=unpacked_size,
    )
    return b"BMP24RLE" + bmp_header + _encode_bmprle_pixels(bytes(raw_bgr))


def _make_raw_bmprle(
    width: int,
    height: int,
    payload: bytes,
    *,
    signature: bytes = b"BMP24RLE",
    bmp_magic: bytes = b"BM",
    bpp: int = 24,
    header_size: int = 54,
    unpacked_size: int | None = None,
) -> bytes:
    bmp_header = _make_bmp_header(
        width,
        height,
        bpp=bpp,
        header_size=header_size,
        unpacked_size=unpacked_size,
        bmp_magic=bmp_magic,
    )
    return signature + bmp_header + payload


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("BMP/RLE")
    assert decoder is not None
    assert isinstance(decoder, InterheartBmpRleDecoder)
    assert decoder.tag == "BMP/RLE"
    assert decoder.extensions == ("bmp",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = InterheartBmpRleDecoder()
    valid = _build_bmprle_from_rows([[(10, 20, 30)]])
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, InterheartBmpRleDecoder)

    assert decoder.probe(BinaryReader(b"BMP24RLE")) is False
    assert decoder.probe(BinaryReader(b"BMP08RLE" + b"\x00" * 64)) is False
    assert decoder.probe(BinaryReader(_make_raw_bmprle(1, 1, b"", bmp_magic=b"XX"))) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_decode_and_encode_png() -> None:
    # 4x3 image with repeated colors (exercises RLE runs) and distinct pixels
    rows = [
        [(255, 0, 0), (255, 0, 0), (255, 0, 0), (0, 255, 0)],
        [(0, 0, 255), (0, 0, 255), (12, 34, 56), (78, 90, 123)],
        [(200, 150, 100), (200, 150, 100), (200, 150, 100), (200, 150, 100)],
    ]
    data = _build_bmprle_from_rows(rows)
    decoder = InterheartBmpRleDecoder()
    reader = BinaryReader(data, name="sample.bmp")

    meta = decoder.read_meta(reader)
    assert meta.width == 4
    assert meta.height == 3
    assert meta.bpp == 24
    assert meta.format == "BMP/RLE"

    decoded = decoder.decode(reader)
    assert decoded.width == 4
    assert decoded.height == 3
    assert decoded.mode == "RGB"
    expected_rgb = bytes(c for row in rows for px in row for c in px)
    assert decoded.pixels == expected_rgb

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert png_w == 4
    assert png_h == 3
    assert bit_depth == 8
    assert color_type == 2  # RGB


def test_decode_handles_non_multiple_of_4_width_padding() -> None:
    rows = [
        [(10, 20, 30), (40, 50, 60), (70, 80, 90)],
        [(100, 110, 120), (130, 140, 150), (160, 170, 180)],
    ]
    data = _build_bmprle_from_rows(rows)
    decoder = InterheartBmpRleDecoder()
    decoded = decoder.decode(BinaryReader(data, name="padded.bmp"))
    expected_rgb = bytes(c for row in rows for px in row for c in px)
    assert decoded.pixels == expected_rgb


def test_decode_single_pixel_and_rle_zero_extra_count() -> None:
    # Two identical pixels encoded as (r,g,b)(r,g,b)(count=0)
    rows = [[(11, 22, 33), (11, 22, 33)]]
    data = _build_bmprle_from_rows(rows)
    decoder = InterheartBmpRleDecoder()
    decoded = decoder.decode(BinaryReader(data, name="pair.bmp"))
    assert decoded.pixels == bytes((11, 22, 33, 11, 22, 33))


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"BMP24RLE" + b"\x00" * 10,  # truncated header
        _make_raw_bmprle(1, 1, b"\x01\x02\x03", signature=b"BMP08RLE"),  # invalid signature
        _make_raw_bmprle(1, 1, b"\x01\x02\x03", bmp_magic=b"XX"),  # invalid embedded BMP magic
        _make_raw_bmprle(0, 1, b""),  # zero width
        _make_raw_bmprle(1, 0, b""),  # zero height
        _make_raw_bmprle(16385, 1, b""),  # exceeds MAX_IMAGE_DIM
        _make_raw_bmprle(1, 1, b"\x01\x02\x03", bpp=8),  # unsupported bpp
        _make_raw_bmprle(1, 1, b"\x01\x02\x03", header_size=12),  # too-small header_size
        _make_raw_bmprle(1, 1, b"\x01\x02\x03", unpacked_size=50),  # unpacked_size <= header_size
        _make_raw_bmprle(4, 2, b"\x01\x02\x03", unpacked_size=60),  # unpacked_size < header + pixels
        _make_raw_bmprle(2, 1, b""),  # truncated before first triplet
        _make_raw_bmprle(4, 1, b"\x01\x02\x03\x04\x05"),  # truncated mid-stream
        _make_raw_bmprle(4, 1, b"\x01\x02\x03\x01\x02\x03\x01"),  # truncated RLE count
        _make_raw_bmprle(4, 1, b"\x01\x02\x03\x01\x02\x03\xff\x00"),  # RLE run overflows output
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = InterheartBmpRleDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.bmp"))
