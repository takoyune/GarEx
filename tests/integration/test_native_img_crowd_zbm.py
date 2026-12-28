"""Integration tests for the native Crowd ZBM image decoder."""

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
from garex.backends.native.images.crowd_zbm import CrowdZbmDecoder
from garex.backends.native.images.lz_bm import BmLzDecoder
from garex.errors import CorruptArchiveError


def _make_bmp(
    width: int,
    height: int,
    bpp: int,
    pixel_rows: bytes,
    *,
    palette: bytes = b"",
    top_down: bool = False,
    compression: int = 0,
    extra_header: bytes = b"",
) -> bytes:
    """Build a minimal Windows BITMAPINFOHEADER BMP byte buffer."""
    dib_size = 40
    pixel_offset = 14 + dib_size + len(extra_header) + len(palette)
    file_size = pixel_offset + len(pixel_rows)
    file_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, pixel_offset)
    signed_h = -height if top_down else height
    colors_used = (len(palette) // 4) if palette else 0
    info_header = struct.pack(
        "<IiiHHIIiiII",
        dib_size,
        width,
        signed_h,
        1,
        bpp,
        compression,
        len(pixel_rows),
        0,
        0,
        colors_used,
        0,
    )
    return file_header + info_header + extra_header + palette + pixel_rows


def _xor_prefix(data: bytes, count: int) -> bytes:
    out = bytearray(data)
    for i in range(min(count, len(out))):
        out[i] ^= 0xFF
    return bytes(out)


def _lzss_encode_literals(payload: bytes) -> bytes:
    """Encode bytes as an Okumura LZSS stream using literal flag bytes."""
    out = bytearray()
    for i in range(0, len(payload), 8):
        chunk = payload[i : i + 8]
        ctl = (1 << len(chunk)) - 1
        out.append(ctl)
        out.extend(chunk)
    return bytes(out)


def _wrap_zbm(
    bmp: bytes,
    *,
    signature: bytes = b"SZDD",
    data_length: int | None = None,
    xor_count: int = 100,
    lzss_payload: bytes | None = None,
) -> bytes:
    """Wrap a BMP stream inside a 14-byte SZDD header with leading XOR 0xFF."""
    obfuscated = _xor_prefix(bmp, xor_count)
    payload = _lzss_encode_literals(obfuscated) if lzss_payload is None else lzss_payload
    length = len(bmp) if data_length is None else data_length
    header = signature + b"\x88\xf0\x27\x33A\x00" + struct.pack("<i", length)
    return header + payload


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("ZBM")
    assert decoder is not None
    assert isinstance(decoder, CrowdZbmDecoder)
    assert decoder.tag == "ZBM"
    assert decoder.extensions == (".zbm",)
    assert decoder.aliases == ()


def test_probe_distinguishes_zbm_from_bm_lz() -> None:
    zbm_decoder = CrowdZbmDecoder()
    bmp = _make_bmp(1, 1, 24, b"\x00\x00\xFF\x00")
    zbm_data = _wrap_zbm(bmp)
    plain_bm_lz = b"SZDD\x88\xf0\x27\x33A\x00" + struct.pack("<i", len(bmp)) + _lzss_encode_literals(bmp)

    assert zbm_decoder.probe(BinaryReader(zbm_data)) is True
    assert isinstance(probe_native_image(BinaryReader(zbm_data)), CrowdZbmDecoder)

    assert zbm_decoder.probe(BinaryReader(plain_bm_lz)) is False
    assert isinstance(probe_native_image(BinaryReader(plain_bm_lz)), BmLzDecoder)

    assert zbm_decoder.probe(BinaryReader(b"SZDD")) is False
    assert zbm_decoder.probe(BinaryReader(b"SZDE" + b"\x00" * 16)) is False
    assert zbm_decoder.probe(BinaryReader(b"")) is False


def test_read_meta_decode_24bpp_bottom_up_and_encode_png() -> None:
    # 2x2 image, stride = 8 bytes (2 bytes padding per row)
    row_bottom = b"\xFF\x00\x00" + b"\x00\xFF\x00" + b"\x00\x00"  # blue, green
    row_top = b"\x00\x00\xFF" + b"\xFF\xFF\xFF" + b"\x00\x00"     # red, white
    bmp = _make_bmp(2, 2, 24, row_bottom + row_top, top_down=False)
    data = _wrap_zbm(bmp)

    decoder = CrowdZbmDecoder()
    reader = BinaryReader(data, name="sample24.zbm")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "ZBM"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0, 255, 255, 255,
        0, 0, 255, 0, 255, 0,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 2)


def test_decode_large_bmp_xor_stops_at_100_bytes() -> None:
    # 8x8 24bpp image -> 192 bytes of pixel data (total BMP = 246 bytes > 100)
    pixel_rows = bytes([(i * 3) & 0xFF for i in range(8 * 8 * 3)])
    bmp = _make_bmp(8, 8, 24, pixel_rows, top_down=True)
    assert len(bmp) > 100
    data = _wrap_zbm(bmp, xor_count=100)

    decoder = CrowdZbmDecoder()
    decoded = decoder.decode(BinaryReader(data, name="large.zbm"))
    assert decoded.width == 8
    assert decoded.height == 8
    assert decoded.mode == "RGB"
    expected_rgb = bytearray(len(pixel_rows))
    for i in range(0, len(pixel_rows), 3):
        expected_rgb[i] = pixel_rows[i + 2]
        expected_rgb[i + 1] = pixel_rows[i + 1]
        expected_rgb[i + 2] = pixel_rows[i]
    assert decoded.pixels == bytes(expected_rgb)


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"SZDD\x00\x00",  # truncated header
        b"SZDD\x88\xf0\x27\x33A\x00" + struct.pack("<i", 54),  # missing LZSS payload
        _wrap_zbm(_make_bmp(1, 1, 24, b"\x00\x00\x00\x00"), signature=b"BAD!"),  # invalid sig
        _wrap_zbm(b"XX" + b"\x00" * 52),  # invalid embedded BMP magic after XOR
        _wrap_zbm(_make_bmp(0, 2, 24, b"")),  # zero width
        _wrap_zbm(_make_bmp(2, 0, 24, b"")),  # zero height
        _wrap_zbm(_make_bmp(MAX_IMAGE_DIM + 1, 1, 24, b"")),  # exceeds MAX_IMAGE_DIM
        _wrap_zbm(_make_bmp(1, 1, 12, b"\x00" * 4)),  # unsupported bpp
    ],
)
def test_corrupt_inputs_raise_on_meta_and_decode(bad_data: bytes) -> None:
    decoder = CrowdZbmDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.zbm"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.zbm"))


@pytest.mark.parametrize(
    "bad_data",
    [
        _wrap_zbm(_make_bmp(2, 2, 24, b"\x00" * 4)),  # truncated BMP pixel data
        _wrap_zbm(_make_bmp(1, 1, 24, b"\x00\x00\x00\x00"), data_length=0),  # zero data_length
        _wrap_zbm(_make_bmp(1, 1, 24, b"\x00\x00\x00\x00"), data_length=-1),  # negative data_length
    ],
)
def test_corrupt_decode_bounds_raise(bad_data: bytes) -> None:
    decoder = CrowdZbmDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad_bounds.zbm"))
