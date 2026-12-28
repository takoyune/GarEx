"""Integration tests for the pure-Python FC01 WM2 bitmap mask decoder."""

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
from garex.backends.native.images.fc01_wm2 import Fc01Wm2ImageDecoder
from garex.errors import CorruptArchiveError


def _make_wm2(
    width: int,
    height: int,
    rows: list[tuple[int, int, int, int]],
    data: bytes = b"",
    *,
    signature: bytes = b"2.0\x00",
) -> bytes:
    header = signature + struct.pack("<II", width, height)
    table = b"".join(struct.pack("<iiii", *entry) for entry in rows)
    return header + table + data


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("WM2")
    assert decoder is not None
    assert isinstance(decoder, Fc01Wm2ImageDecoder)
    assert decoder.tag == "WM2"
    assert decoder.extensions == ("wm2",)
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = Fc01Wm2ImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"2.0\x00\x01\x00"))  # < 12 bytes
    assert not decoder.probe(BinaryReader(_make_wm2(2, 2, [], signature=b"BAD\x00")))
    assert not decoder.probe(BinaryReader(_make_wm2(0, 2, [])))
    assert not decoder.probe(BinaryReader(_make_wm2(2, 0, [])))
    assert not decoder.probe(BinaryReader(_make_wm2(MAX_IMAGE_DIM + 1, 1, [])))


def test_invalid_signature_and_truncated_header_raise() -> None:
    decoder = Fc01Wm2ImageDecoder()
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(_make_wm2(2, 2, [], signature=b"NOPE")))

    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"2.0\x00\x02\x00"))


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
    decoder = Fc01Wm2ImageDecoder()
    data = _make_wm2(width, height, [])
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(data))


def test_truncated_row_table_raises() -> None:
    decoder = Fc01Wm2ImageDecoder()
    # height=2 requires 12 + 32 = 44 bytes, provide only 1 entry (28 bytes)
    blob = _make_wm2(4, 2, [(0, 0, 0, 0)])
    with pytest.raises(CorruptArchiveError, match="row table"):
        decoder.decode(BinaryReader(blob))


@pytest.mark.parametrize(
    ("row", "payload"),
    [
        ((1, -1, 2, 0), b"\x11\x22"),      # negative x_offset
        ((1, 0, -1, 0), b"\x11\x22"),      # negative length
        ((1, 3, 2, 0), b"\x11\x22"),       # x_offset + length > width (4)
        ((1, 0, 2, -1), b"\x11\x22"),      # negative rel_offset
        ((1, 0, 3, 0), b"\x11\x22"),       # data extends beyond EOF
        ((1, 0, 2, 1), b"\x11\x22"),       # rel_offset + length beyond EOF
    ],
)
def test_corrupt_row_bounds_raise(
    row: tuple[int, int, int, int],
    payload: bytes,
) -> None:
    decoder = Fc01Wm2ImageDecoder()
    blob = _make_wm2(4, 1, [row], data=payload)
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(blob))


def test_decode_sparse_rows_and_encode_png() -> None:
    decoder = Fc01Wm2ImageDecoder()
    # 4x3 grayscale mask:
    # row 0: active span x=1..3 -> [0x00, 0x40, 0x80, 0x00] (from data offset 2)
    # row 1: inactive (flag=0) -> [0x00, 0x00, 0x00, 0x00]
    # row 2: active span x=0..2 -> [0xFF, 0x20, 0x00, 0x00] (from data offset 0)
    payload = bytes([0xFF, 0x20, 0x40, 0x80])
    rows = [
        (1, 1, 2, 2),
        (0, 0, 0, 0),
        (1, 0, 2, 0),
    ]
    blob = _make_wm2(4, 3, rows, data=payload)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (4, 3, 8, "WM2")

    img = decoder.decode(reader)
    expected = bytes([
        0x00, 0x40, 0x80, 0x00,
        0x00, 0x00, 0x00, 0x00,
        0xFF, 0x20, 0x00, 0x00,
    ])
    assert (img.width, img.height, img.mode) == (4, 3, "L")
    assert img.pixels == expected

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type = struct.unpack(">I4s", png[8:16])
    assert (ihdr_len, ihdr_type) == (13, b"IHDR")
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (4, 3, 8, 0)  # grayscale
    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    scanlines = zlib.decompress(png[41 : 41 + idat_len])
    assert scanlines == (
        b"\x00" + expected[0:4]
        + b"\x00" + expected[4:8]
        + b"\x00" + expected[8:12]
    )


def test_active_row_with_zero_length_is_noop() -> None:
    decoder = Fc01Wm2ImageDecoder()
    blob = _make_wm2(3, 1, [(1, 1, 0, 0)])
    img = decoder.decode(BinaryReader(blob))
    assert (img.width, img.height, img.mode) == (3, 1, "L")
    assert img.pixels == b"\x00\x00\x00"
