"""Integration tests for the native Pandora XL24 image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.pandora_xl24 import PandoraXl24Decoder
from garex.errors import CorruptArchiveError


def _make_xl24_header(
    width: int,
    height: int,
    *,
    signature: bytes = b"XL24",
    reserved: bytes = b"\x00\x00\x00\x00",
) -> bytes:
    return signature + reserved + struct.pack("<II", width, height)


def _build_xl24_from_rows(rows: list[list[tuple[int, int, int]]]) -> bytes:
    """Encode top-down RGB rows into a synthetic XL24 stream exercising all ops."""
    height = len(rows)
    width = len(rows[0]) if height else 0
    stride = width * 3

    def to_bgr_bytes(row: list[tuple[int, int, int]]) -> bytes:
        out = bytearray()
        for r, g, b in row:
            out.extend((b, g, r))
        return bytes(out)

    bgr_rows = [to_bgr_bytes(row) for row in rows]
    payload = bytearray()
    prev_row: bytes | None = None

    # Encode bottom-to-top
    for y in range(height - 1, -1, -1):
        cur = bgr_rows[y]
        if prev_row is not None:
            diff = bytes(cur[i] ^ prev_row[i] for i in range(stride))
        else:
            diff = cur
        prev_row = cur

        pixels = [diff[i : i + 3] for i in range(0, stride, 3)]
        x = 0
        while x < width:
            # Remaining pixels all zero -> 0x80 end-of-row
            if all(p == b"\x00\x00\x00" for p in pixels[x:]):
                payload.append(0x80)
                break

            # Remaining pixels identical -> 0xFF fill-row
            if len(set(pixels[x:])) == 1 and pixels[x] != b"\x00\x00\x00":
                payload.append(0xFF)
                payload.extend(pixels[x])
                break

            # Zero skip run
            if pixels[x] == b"\x00\x00\x00":
                run = 1
                while x + run < width and pixels[x + run] == b"\x00\x00\x00" and run < 257:
                    run += 1
                if run == 1:
                    payload.append(0x01)
                else:
                    payload.append(0x00)
                    payload.append(run - 2)
                x += run
                continue

            # Repeat run of identical non-zero pixel
            run = 1
            while x + run < width and pixels[x + run] == pixels[x] and run < 0x7E:
                run += 1
            if run >= 2:
                payload.append(0x80 + run)
                payload.extend(pixels[x])
                x += run
                continue

            # Literal run
            lit_start = x
            x += 1
            while x < width and (x - lit_start) < 0x7F:
                if pixels[x] == b"\x00\x00\x00":
                    break
                if x + 1 < width and pixels[x] == pixels[x + 1]:
                    break
                x += 1
            count = x - lit_start
            if count == 1:
                payload.append(0x81)
                payload.extend(pixels[lit_start])
            else:
                payload.append(count)
                for p in pixels[lit_start:x]:
                    payload.extend(p)

    return _make_xl24_header(width, height) + bytes(payload)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("XL24")
    assert decoder is not None
    assert isinstance(decoder, PandoraXl24Decoder)
    assert decoder.tag == "XL24"
    assert decoder.extensions == ("bmp",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = PandoraXl24Decoder()
    valid = _build_xl24_from_rows([[(10, 20, 30)]])
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, PandoraXl24Decoder)

    assert decoder.probe(BinaryReader(b"XL24")) is False
    assert decoder.probe(BinaryReader(b"XL25" + b"\x00" * 20)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_decode_and_encode_png() -> None:
    # 5x4 image exercising:
    # - literal runs
    # - repeat runs (0x81..0xFE)
    # - fill-row (0xFF)
    # - end-of-row skip (0x80)
    # - single-pixel skip (0x01)
    # - multi-pixel zero skip (0x00, count)
    # - vertical XOR prediction across rows
    rows = [
        [(255, 0, 0), (1, 2, 3), (4, 5, 6), (4, 5, 6), (4, 5, 6)],       # top: diff vs row 1
        [(255, 0, 0), (9, 8, 7), (4, 5, 6), (4, 5, 6), (4, 5, 6)],       # row 1: 1 skip + lit + end-of-row
        [(255, 0, 0), (255, 0, 0), (255, 0, 0), (255, 0, 0), (10, 20, 30)],  # row 2: 0x00 skip + lit
        [(255, 0, 0), (255, 0, 0), (255, 0, 0), (255, 0, 0), (255, 0, 0)],   # bottom: 0xFF fill
    ]
    data = _build_xl24_from_rows(rows)
    decoder = PandoraXl24Decoder()
    reader = BinaryReader(data, name="sample.bmp")

    meta = decoder.read_meta(reader)
    assert meta.width == 5
    assert meta.height == 4
    assert meta.bpp == 24
    assert meta.format == "XL24"

    decoded = decoder.decode(reader)
    assert decoded.width == 5
    assert decoded.height == 4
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
    assert png_w == 5
    assert png_h == 4
    assert bit_depth == 8
    assert color_type == 2  # RGB


def test_decode_all_control_codes_explicit() -> None:
    # 4x3 image with explicit raw command bytes
    # Bottom row (y=2): 0xFF fill with BGR (10, 20, 30) -> RGB (30, 20, 10)
    # Middle row (y=1): 0x00 0x00 (skip 2), 0x82 BGR (1,2,3) (repeat 2)
    #   XOR with bottom row -> px 0,1 = (30,20,10), px 2,3 = (30^3, 20^2, 10^1)
    # Top row (y=0): 0x01 (skip 1), 0x01 (literal 1) BGR (0x0F,0x0F,0x0F), 0x80 (end of row)
    header = _make_xl24_header(4, 3)
    payload = bytes([
        # y=2
        0xFF, 10, 20, 30,
        # y=1
        0x00, 0x00,
        0x82, 1, 2, 3,
        # y=0: skip 1, repeat 1 (0x81) with BGR (0x05, 0x06, 0x07), end-of-row (0x80)
        0x01,
        0x81, 0x05, 0x06, 0x07,
        0x80,
    ])
    decoder = PandoraXl24Decoder()
    decoded = decoder.decode(BinaryReader(header + payload, name="explicit.bmp"))

    row2 = [(30, 20, 10)] * 4
    row1 = [
        (30, 20, 10),
        (30, 20, 10),
        (30 ^ 3, 20 ^ 2, 10 ^ 1),
        (30 ^ 3, 20 ^ 2, 10 ^ 1),
    ]
    row0 = [
        row1[0],
        (row1[1][0] ^ 0x07, row1[1][1] ^ 0x06, row1[1][2] ^ 0x05),
        row1[2],
        row1[3],
    ]
    expected = bytes(c for row in (row0, row1, row2) for px in row for c in px)
    assert decoded.pixels == expected


def test_decode_single_pixel() -> None:
    data = _make_xl24_header(1, 1) + bytes([0xFF, 1, 2, 3])
    decoder = PandoraXl24Decoder()
    decoded = decoder.decode(BinaryReader(data, name="one.bmp"))
    assert decoded.pixels == bytes((3, 2, 1))


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"XL24" + b"\x00" * 4,  # truncated header
        _make_xl24_header(1, 1, signature=b"XL25") + bytes([0xFF, 0, 0, 0]),  # invalid signature
        _make_xl24_header(0, 1),  # zero width
        _make_xl24_header(1, 0),  # zero height
        _make_xl24_header(16385, 1),  # exceeds MAX_IMAGE_DIM
        _make_xl24_header(2, 1),  # truncated before control byte
        _make_xl24_header(2, 1) + bytes([0x00]),  # truncated skip count
        _make_xl24_header(2, 1) + bytes([0x00, 0x01]),  # skip count exceeds row width (1+2=3 > 2)
        _make_xl24_header(2, 1) + bytes([0xFF, 1, 2]),  # truncated fill pixel
        _make_xl24_header(2, 1) + bytes([0x83, 1, 2, 3]),  # repeat run exceeds row width (3 > 2)
        _make_xl24_header(2, 1) + bytes([0x82, 1, 2]),  # truncated repeat pixel
        _make_xl24_header(2, 1) + bytes([0x03, 1, 2, 3]),  # literal run exceeds row width (3 > 2)
        _make_xl24_header(2, 1) + bytes([0x02, 1, 2, 3, 4, 5]),  # truncated literal bytes
        _make_xl24_header(1, 2) + bytes([0x80]),  # truncated before second row
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = PandoraXl24Decoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.bmp"))
