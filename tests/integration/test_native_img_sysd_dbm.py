"""Integration tests for the native SYSD DBM image decoder."""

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
from garex.backends.native.images.sysd_dbm import SysdDbmDecoder
from garex.errors import CorruptArchiveError


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode bytes as valid Okumura LZSS literal-only blocks (flag bit = 1)."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        flags = (1 << len(chunk)) - 1
        out.append(flags)
        out.extend(chunk)
    return bytes(out)


def _make_dbm(
    width: int,
    height: int,
    bgr_bottom_up: bytes,
    *,
    sig: int = 0x004D44,
    packed: bool = False,
    file_size_override: int | None = None,
    raw_packed_size_override: int | None = None,
    unpacked_size_override: int | None = None,
    payload_override: bytes | None = None,
) -> bytes:
    """Build a synthetic DBM image stream."""
    if payload_override is not None:
        payload = payload_override
    elif packed:
        payload = _lzss_encode_literals(bgr_bottom_up)
    else:
        payload = bgr_bottom_up

    raw_packed_size = (
        len(payload) + 9 if raw_packed_size_override is None else raw_packed_size_override
    )
    unpacked_size = (
        len(bgr_bottom_up) if unpacked_size_override is None else unpacked_size_override
    )
    payload_header = struct.pack("<BiI", 1 if packed else 0, raw_packed_size, unpacked_size)
    total_size = 0x18 + len(payload_header) + len(payload)
    header_size = total_size if file_size_override is None else file_size_override

    header = bytearray(0x18)
    struct.pack_into("<II", header, 0x00, sig, header_size)
    struct.pack_into("<HH", header, 0x0A, width, height)
    return bytes(header) + payload_header + payload


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("DBM")
    assert decoder is not None
    assert isinstance(decoder, SysdDbmDecoder)
    assert decoder.tag == "DBM"
    assert decoder.extensions == ("dbm",)
    assert decoder.aliases == ()


@pytest.mark.parametrize("sig", [0x004D44, 0x014D44, 0x044D44])
def test_probe_valid_signatures(sig: int) -> None:
    decoder = SysdDbmDecoder()
    data = _make_dbm(1, 1, b"\x01\x02\x03", sig=sig)
    reader = BinaryReader(data, name="valid.dbm")
    assert decoder.probe(reader) is True
    assert isinstance(probe_native_image(reader), SysdDbmDecoder)


def test_probe_invalid() -> None:
    decoder = SysdDbmDecoder()
    assert decoder.probe(BinaryReader(b"")) is False
    assert decoder.probe(BinaryReader(b"DM\x00\x00" + b"\x00" * 10)) is False
    assert decoder.probe(BinaryReader(_make_dbm(1, 1, b"\x00\x00\x00", sig=0x024D44))) is False
    assert decoder.probe(
        BinaryReader(_make_dbm(1, 1, b"\x00\x00\x00", file_size_override=999))
    ) is False


def test_decode_unpacked_bottom_up_and_encode_png() -> None:
    # 2x2 BGR24 bottom-up:
    # Bottom row (y=1): blue (255,0,0 BGR), green (0,255,0 BGR)
    # Top row    (y=0): red  (0,0,255 BGR), white (255,255,255 BGR)
    row_bottom = bytes([255, 0, 0, 0, 255, 0])
    row_top = bytes([0, 0, 255, 255, 255, 255])
    data = _make_dbm(2, 2, row_bottom + row_top, sig=0x014D44, packed=False)

    decoder = SysdDbmDecoder()
    reader = BinaryReader(data, name="raw.dbm")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "DBM"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,    255, 255, 255,
        0, 0, 255,    0, 255, 0,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 2)


def test_decode_lzss_packed_and_encode_png() -> None:
    row_bottom = bytes([10, 20, 30, 40, 50, 60])
    row_top = bytes([70, 80, 90, 100, 110, 120])
    data = _make_dbm(2, 2, row_bottom + row_top, sig=0x044D44, packed=True)

    decoder = SysdDbmDecoder()
    reader = BinaryReader(data, name="packed.dbm")

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 24, "DBM")

    decoded = decoder.decode(reader)
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        90, 80, 70,   120, 110, 100,
        30, 20, 10,   60, 50, 40,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"DM\x00\x00" + b"\x00" * 10,  # truncated header (< 0x18)
        _make_dbm(1, 1, b"\x00\x00\x00", sig=0x024D44),  # invalid signature
        _make_dbm(1, 1, b"\x00\x00\x00", file_size_override=0x20),  # mismatched file size
        _make_dbm(0, 2, b""),  # zero width
        _make_dbm(2, 0, b""),  # zero height
        _make_dbm(MAX_IMAGE_DIM + 1, 1, b""),  # width exceeds MAX_IMAGE_DIM
    ],
)
def test_corrupt_header_raises(bad_data: bytes) -> None:
    decoder = SysdDbmDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.dbm"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.dbm"))


@pytest.mark.parametrize(
    "bad_data",
    [
        # Header only (0x18 bytes) with matching file size: missing 9-byte payload header
        struct.pack("<II", 0x004D44, 0x18) + b"\x00\x00" + struct.pack("<HH", 1, 1) + b"\x00" * 10,
        # unpacked_size smaller than width * height * 3
        _make_dbm(2, 2, b"\x00" * 12, unpacked_size_override=4),
        # raw payload shorter than declared unpacked_size
        _make_dbm(2, 2, b"\x00" * 12, packed=False, payload_override=b"\x00" * 6),
        # packed raw_packed_size < 9 (negative packed_size)
        _make_dbm(1, 1, b"\x00" * 3, packed=True, raw_packed_size_override=5),
        # packed_size exceeds file bounds
        _make_dbm(1, 1, b"\x00" * 3, packed=True, raw_packed_size_override=100),
        # compressed stream terminates early, producing fewer pixels than expected
        _make_dbm(2, 2, b"\x00" * 12, packed=True, payload_override=b"\x01\xAA"),
    ],
)
def test_corrupt_payload_raises(bad_data: bytes) -> None:
    decoder = SysdDbmDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad_payload.dbm"))
