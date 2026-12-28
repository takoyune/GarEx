"""Integration tests for the native GsPack GsPIC image decoder."""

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
from garex.backends.native.images.gspack_gspic import GsPackPicDecoder
from garex.errors import CorruptArchiveError

_GSPIC_SIG = 0x00040000


def _lzss_store(data: bytes) -> bytes:
    """Encode raw bytes as valid Okumura 1989 LZSS literal blocks."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _build_gspic(
    width: int,
    height: int,
    bpp: int,
    raw_payload: bytes,
    *,
    signature: int = _GSPIC_SIG,
    header_size: int = 0x20,
    unpacked_size: int | None = None,
    packed_size: int | None = None,
    extra: int = 0,
    offset_x: int = 0,
    offset_y: int = 0,
) -> bytes:
    """Build a synthetic GsPIC image buffer with LZSS-stored payload."""
    compressed = _lzss_store(raw_payload)
    declared_packed = len(compressed) if packed_size is None else packed_size
    declared_unpacked = len(raw_payload) if unpacked_size is None else unpacked_size
    base = struct.pack(
        "<IIIIIIIi",
        signature,
        declared_packed,
        declared_unpacked,
        header_size,
        0,
        width,
        height,
        bpp,
    )
    if header_size >= 0x2C:
        ext = struct.pack("<iii", extra, offset_x, offset_y)
        pad = b"\x00" * (header_size - 0x2C)
        header = base + ext + pad
    else:
        pad = b"\x00" * max(0, header_size - len(base))
        header = base + pad
    return header + compressed


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("GsPIC")
    assert decoder is not None
    assert isinstance(decoder, GsPackPicDecoder)
    assert decoder.tag == "GsPIC"
    assert decoder.extensions == ("pic",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = GsPackPicDecoder()
    valid = _build_gspic(1, 1, 24, b"\x00\x00\xFF")

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), GsPackPicDecoder)

    assert decoder.probe(BinaryReader(b"")) is False
    assert decoder.probe(BinaryReader(b"\x00\x00\x04\x00" + b"\x00" * 16)) is False
    assert decoder.probe(
        BinaryReader(_build_gspic(1, 1, 24, b"\x00\x00\xFF", signature=0xDEADBEEF))
    ) is False


def test_decode_24bpp_and_encode_png() -> None:
    # 2x2 BGR24 top-down: red, green / blue, white
    raw = bytes([
        0, 0, 255,    0, 255, 0,
        255, 0, 0,    255, 255, 255,
    ])
    data = _build_gspic(2, 2, 24, raw, header_size=0x2C, extra=0, offset_x=12, offset_y=-4)

    decoder = GsPackPicDecoder()
    reader = BinaryReader(data, name="sample24.pic")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "GsPIC"
    assert meta.offset_x == 12
    assert meta.offset_y == -4

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.offset_x == 12
    assert decoded.offset_y == -4
    assert decoded.pixels == bytes([
        255, 0, 0,    0, 255, 0,
        0, 0, 255,    255, 255, 255,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 2)


def test_decode_8bpp_paletted() -> None:
    palette = bytearray(256 * 4)
    # idx 0: red (BGRX)
    palette[0:4] = bytes([0, 0, 255, 0])
    # idx 1: blue (BGRX)
    palette[4:8] = bytes([255, 0, 0, 0])
    indices = bytes([0, 1, 1, 0])
    data = _build_gspic(2, 2, 8, bytes(palette) + indices)

    decoder = GsPackPicDecoder()
    reader = BinaryReader(data, name="pal8.pic")
    meta = decoder.read_meta(reader)
    assert meta.bpp == 8
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,  0, 0, 255,
        0, 0, 255,  255, 0, 0,
    ])


def test_decode_16bpp_bgr565() -> None:
    # Red (0xF800), Green (0x07E0) in RGB565
    raw = struct.pack("<HH", 0xF800, 0x07E0)
    data = _build_gspic(2, 1, 16, raw)

    decoder = GsPackPicDecoder()
    decoded = decoder.decode(BinaryReader(data, name="rgb565.pic"))
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([255, 0, 0, 0, 255, 0])


def test_decode_32bpp_alpha_modes() -> None:
    raw_with_alpha = bytes([
        0, 0, 255, 128,
        255, 0, 0, 255,
    ])
    # extra != 0 and non-zero alpha -> preserve alpha
    data_alpha = _build_gspic(2, 1, 32, raw_with_alpha, header_size=0x2C, extra=1)
    decoded_alpha = GsPackPicDecoder().decode(BinaryReader(data_alpha))
    assert decoded_alpha.mode == "RGBA"
    assert decoded_alpha.pixels == bytes([255, 0, 0, 128, 0, 0, 255, 255])

    # extra == 0 -> force opaque
    data_no_extra = _build_gspic(2, 1, 32, raw_with_alpha, header_size=0x2C, extra=0)
    decoded_opaque = GsPackPicDecoder().decode(BinaryReader(data_no_extra))
    assert decoded_opaque.mode == "RGBA"
    assert decoded_opaque.pixels == bytes([255, 0, 0, 255, 0, 0, 255, 255])

    # extra != 0 but all alpha bytes zero -> force opaque
    raw_zero_alpha = bytes([10, 20, 30, 0])
    data_zero_alpha = _build_gspic(1, 1, 32, raw_zero_alpha, header_size=0x2C, extra=1)
    decoded_zero = GsPackPicDecoder().decode(BinaryReader(data_zero_alpha))
    assert decoded_zero.mode == "RGBA"
    assert decoded_zero.pixels == bytes([30, 20, 10, 255])


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"\x00\x00\x04\x00" + b"\x00" * 10,  # truncated header
        _build_gspic(1, 1, 24, b"\x00\x00\x00", signature=0x12345678),  # invalid sig
        _build_gspic(1, 1, 24, b"\x00\x00\x00", header_size=0x10),  # header_size < min
        _build_gspic(1, 1, 24, b"\x00\x00\x00", header_size=0x200)[:0x2C],  # header_size >= len
        _build_gspic(1, 1, 24, b"\x00\x00\x00", packed_size=0),  # zero packed size
        _build_gspic(1, 1, 24, b"\x00\x00\x00", packed_size=9999),  # packed out of bounds
        _build_gspic(0, 2, 24, b""),  # zero width
        _build_gspic(2, 0, 24, b""),  # zero height
        _build_gspic(MAX_IMAGE_DIM + 1, 1, 24, b""),  # exceeds MAX_IMAGE_DIM
        _build_gspic(1, 1, 12, b"\x00\x00"),  # unsupported bpp
    ],
)
def test_corrupt_header_raises(bad_data: bytes) -> None:
    decoder = GsPackPicDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.pic"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.pic"))


def test_corrupt_unpacked_size_and_truncated_payload_raise() -> None:
    decoder = GsPackPicDecoder()
    small_unpacked = _build_gspic(2, 2, 24, b"\x00" * 12, unpacked_size=4)
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(small_unpacked, name="small.pic"))

    truncated_payload = _build_gspic(2, 2, 24, b"\x00" * 6, unpacked_size=12)
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(truncated_payload, name="trunc.pic"))
