"""Integration tests for the native Interheart KG image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.interheart_kg import InterheartKgDecoder
from garex.errors import CorruptArchiveError


def _encode_kg_row(row: list[tuple[int, int, int, int]]) -> bytes:
    """Encode an RGBA row into KG packet format (alpha, count[, R, G, B...])."""
    out = bytearray()
    i = 0
    n = len(row)
    while i < n:
        alpha = row[i][3]
        run = 0
        while i + run < n and row[i + run][3] == alpha and run < 256:
            run += 1
        encoded_count = 0 if run == 256 else run
        out.extend((alpha, encoded_count))
        if alpha != 0:
            for r, g, b, _a in row[i : i + run]:
                out.extend((r, g, b))
        i += run
    return bytes(out)


def _make_kg(
    width: int,
    height: int,
    row_offsets: list[int],
    payload: bytes,
    *,
    packed_size: int | None = None,
    signature: bytes = b"GCGK",
) -> bytes:
    if packed_size is None:
        packed_size = max(1, len(payload))
    header = struct.pack("<4sHHi", signature, width, height, packed_size)
    table = struct.pack(f"<{len(row_offsets)}I", *row_offsets) if row_offsets else b""
    return header + table + payload


def _build_kg_from_rows(rows: list[list[tuple[int, int, int, int]]]) -> bytes:
    height = len(rows)
    width = len(rows[0]) if height else 0
    payload = bytearray()
    offsets: list[int] = []
    for row in rows:
        offsets.append(len(payload))
        payload.extend(_encode_kg_row(row))
    return _make_kg(width, height, offsets, bytes(payload))


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("KG")
    assert decoder is not None
    assert isinstance(decoder, InterheartKgDecoder)
    assert decoder.tag == "KG"
    assert decoder.extensions == ("kg",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = InterheartKgDecoder()
    valid = _build_kg_from_rows([[(255, 0, 0, 255)]])
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, InterheartKgDecoder)

    assert decoder.probe(BinaryReader(b"GCGK")) is False
    assert decoder.probe(BinaryReader(b"GCGX" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(_make_kg(1, 1, [0], b"\x00\x01", packed_size=0))) is False
    assert decoder.probe(BinaryReader(_make_kg(1, 1, [0], b"\x00\x01", packed_size=-5))) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_and_decode_pixels_and_png() -> None:
    rows = [
        [(255, 0, 0, 255), (0, 0, 0, 0), (10, 200, 30, 128)],
        [(0, 0, 0, 0), (0, 0, 0, 0), (40, 50, 220, 200)],
    ]
    data = _build_kg_from_rows(rows)
    decoder = InterheartKgDecoder()
    reader = BinaryReader(data, name="sample.kg")

    meta = decoder.read_meta(reader)
    assert meta.width == 3
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "KG"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 3
    assert decoded.height == 2
    assert decoded.mode == "RGBA"
    expected_rgba = bytes(channel for row in rows for px in row for channel in px)
    assert decoded.pixels == expected_rgba

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert png_w == 3
    assert png_h == 2
    assert bit_depth == 8
    assert color_type == 6  # RGBA


def test_decode_count_zero_means_256_and_shared_row_offsets() -> None:
    transparent_row = [(0, 0, 0, 0)] * 256
    opaque_row = [(i % 256, (i * 3) % 256, (i * 7) % 256, 255) for i in range(256)]
    t_bytes = _encode_kg_row(transparent_row)
    o_bytes = _encode_kg_row(opaque_row)
    assert t_bytes == b"\x00\x00"
    assert o_bytes[:2] == b"\xff\x00"

    # Row 0 and row 2 share the same offset pointing to the transparent run.
    payload = t_bytes + o_bytes
    offsets = [0, len(t_bytes), 0]
    data = _make_kg(256, 3, offsets, payload)

    decoder = InterheartKgDecoder()
    decoded = decoder.decode(BinaryReader(data, name="run256.kg"))
    expected = bytes(
        c for row in (transparent_row, opaque_row, transparent_row) for px in row for c in px
    )
    assert decoded.pixels == expected


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"GCGK" + b"\x00" * 4,  # truncated header
        _make_kg(1, 1, [0], b"\x00\x01", signature=b"BAD!"),  # invalid signature
        _make_kg(1, 1, [0], b"\x00\x01", packed_size=0),  # zero packed_size
        _make_kg(1, 1, [0], b"\x00\x01", packed_size=-1),  # negative packed_size
        _make_kg(0, 1, [0], b"\x00\x01"),  # zero width
        _make_kg(1, 0, [], b"\x00\x01"),  # zero height
        _make_kg(16385, 1, [0], b"\x00\x01"),  # exceeds MAX_IMAGE_DIM
        _make_kg(2, 2, [0], b"\x00\x02"),  # truncated offset table
        _make_kg(2, 1, [99], b"\x00\x02"),  # row offset out of bounds
        _make_kg(2, 1, [0], b"\x00\x03"),  # run count overflows width
        _make_kg(2, 1, [0], b"\x00"),  # truncated packet count
        _make_kg(2, 1, [0], b"\xff\x01\x11\x22"),  # truncated RGB triplet
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = InterheartKgDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.kg"))
