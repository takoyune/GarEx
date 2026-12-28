"""Integration tests for the native ShiinaRio/Forest CHD image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.shiinario_chd import ShiinaRioChdDecoder
from garex.errors import CorruptArchiveError

_SIGNATURE = b"CHD\x00"


def _make_chd(
    width: int,
    height: int,
    row_payloads: list[bytes],
    *,
    signature: bytes = _SIGNATURE,
    offset_x: int = 0,
    offset_y: int = 0,
    leading_zeros: int = 0,
    count_override: int | None = None,
    first_offset_override: int | None = None,
    row_offsets_override: list[int] | None = None,
    reserved: int = 0,
) -> bytes:
    """Build a synthetic CHD binary buffer."""
    entries = [0] * leading_zeros
    count = len(entries) + 1 if count_override is None else count_override
    header_len = 0x0C + (len(entries) + 1) * 4
    first_offset = header_len if first_offset_override is None else first_offset_override
    entries.append(first_offset)

    out = bytearray(struct.pack("<4siI", signature, count, reserved & 0xFFFFFFFF))
    for off in entries:
        out.extend(struct.pack("<I", off))

    if first_offset_override is not None:
        return bytes(out)

    meta_header = struct.pack("<IIii", width, height, offset_x, offset_y)
    out.extend(meta_header)

    row_table_pos = len(out)
    data_start = row_table_pos + height * 4
    row_offsets: list[int] = []
    blob = bytearray()
    for payload in row_payloads:
        row_offsets.append(data_start + len(blob))
        blob.extend(payload)

    if row_offsets_override is not None:
        row_offsets = row_offsets_override

    for row_off in row_offsets:
        out.extend(struct.pack("<I", row_off))
    out.extend(blob)
    return bytes(out)


def _encode_row(skip: int, literals: bytes, *, extended_skip: bool = False, extended_lit: bool = False) -> bytes:
    buf = bytearray()
    if extended_skip or skip >= 0xFF:
        buf.extend(struct.pack("<BH", 0xFF, skip))
    else:
        buf.append(skip)
    if extended_lit or len(literals) == 0 or len(literals) > 0xFF:
        buf.extend(struct.pack("<BH", 0, len(literals)))
    else:
        buf.append(len(literals))
    buf.extend(bytes((b - 0x57) & 0xFF for b in literals))
    return bytes(buf)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("CHD")
    assert decoder is not None
    assert isinstance(decoder, ShiinaRioChdDecoder)
    assert decoder.tag == "CHD"
    assert decoder.extensions == ("chd",)


def test_probe_valid_and_invalid() -> None:
    decoder = ShiinaRioChdDecoder()
    row0 = _encode_row(0, bytes([0x10, 0x20]))
    valid = _make_chd(2, 1, [row0], leading_zeros=1)
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, ShiinaRioChdDecoder)

    assert decoder.probe(BinaryReader(b"")) is False
    assert decoder.probe(BinaryReader(b"CHD\x00")) is False
    assert decoder.probe(BinaryReader(b"BAD\x00" + b"\x00" * 32)) is False
    # count < 0
    bad_neg = struct.pack("<4siI", _SIGNATURE, -1, 0)
    assert decoder.probe(BinaryReader(bad_neg)) is False
    # count > 0xFFFFF
    bad_big = struct.pack("<4siI", _SIGNATURE, 0x100000, 0)
    assert decoder.probe(BinaryReader(bad_big)) is False
    # all zero offsets
    all_zero = struct.pack("<4siII", _SIGNATURE, 1, 0, 0)
    assert decoder.probe(BinaryReader(all_zero)) is False
    # first_offset out of bounds
    oob = _make_chd(2, 1, [row0], first_offset_override=0x1000)
    assert decoder.probe(BinaryReader(oob)) is False


def test_read_meta_decode_and_encode_png() -> None:
    width, height = 4, 3
    # Row 0: skip 0, emit 4 literals (includes wraparound source bytes)
    row0 = _encode_row(0, bytes([0x00, 0x57, 0xAB, 0xFF]))
    # Row 1: skip 1, emit 2 literals, then skip 1 to terminate (w - 1 == 0)
    # Note: per ImageCHD.cs, skip decrements w without advancing dst.
    row1 = _encode_row(1, bytes([0x11, 0x22])) + bytes([1])
    # Row 2: extended skip (0xFF + u16(0)), extended lit (0x00 + u16(3)), then skip 1 to end
    row2 = _encode_row(0, bytes([0x33, 0x44, 0x55]), extended_skip=True, extended_lit=True) + bytes([1])

    data = _make_chd(
        width,
        height,
        [row0, row1, row2],
        offset_x=-12,
        offset_y=34,
        leading_zeros=2,
    )
    reader = BinaryReader(data, name="sample.chd")
    decoder = ShiinaRioChdDecoder()

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 8
    assert meta.format == "CHD"
    assert meta.offset_x == -12
    assert meta.offset_y == 34

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    assert decoded.offset_x == -12
    assert decoded.offset_y == 34

    expected = bytes(
        [
            0x00, 0x57, 0xAB, 0xFF,
            0x11, 0x22, 0x00, 0x00,
            0x33, 0x44, 0x55, 0x00,
        ]
    )
    assert decoded.pixels == expected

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


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"CHD\x00\x01\x00",  # truncated header
        struct.pack("<4siII", b"BAD\x00", 1, 0, 16) + b"\x00" * 16,  # invalid signature
        struct.pack("<4siI", _SIGNATURE, -1, 0),  # negative count
        struct.pack("<4siI", _SIGNATURE, 0x100000, 0),  # count exceeds 0xFFFFF
        struct.pack("<4siI", _SIGNATURE, 0, 0),  # zero count -> no offset
        struct.pack("<4siII", _SIGNATURE, 1, 0, 0),  # all-zero offset table
        struct.pack("<4siI", _SIGNATURE, 2, 0) + struct.pack("<I", 0),  # truncated offset table
        _make_chd(2, 1, [_encode_row(0, b"\x01\x02")], first_offset_override=0x200),  # first_offset OOB
        _make_chd(0, 2, [b"", b""]),  # zero width
        _make_chd(2, 0, []),  # zero height
        _make_chd(MAX_IMAGE_DIM + 1, 1, [b"\x00"]),  # width exceeds limit
        _make_chd(2, 1, [b"\x00"], row_offsets_override=[0x500]),  # row offset OOB
        _make_chd(2, 1, [bytes([3])]),  # skip count exceeds remaining width
        _make_chd(2, 1, [bytes([0, 3, 0, 0, 0])]),  # literal count exceeds remaining width
        _make_chd(2, 1, [bytes([0, 0, 0, 0])]),  # zero-progress loop guard
        _make_chd(2, 1, [bytes([0, 2, 0x10])]),  # truncated literal payload
        _make_chd(2, 1, [bytes([0xFF, 0x00])]),  # truncated extended skip uint16
        _make_chd(2, 1, [bytes([0, 0, 0x01])]),  # truncated extended literal uint16
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = ShiinaRioChdDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.chd"))
