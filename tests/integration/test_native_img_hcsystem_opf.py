"""Integration tests for the pure-Python HCSystem OPF image decoder."""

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
from garex.backends.native.images.hcsystem_opf import HCSystemOpfImageDecoder
from garex.errors import CorruptArchiveError


def _make_opf(
    width: int,
    height: int,
    bpp: int,
    pixels: bytes,
    *,
    signature: bytes = b"OPF ",
    stride: int | None = None,
    data_offset: int = 0x20,
    data_length: int | None = None,
    padding_before: bytes | None = None,
) -> bytes:
    channels = bpp // 8 if bpp in (24, 32) else 4
    row_stride = width * channels if stride is None else stride
    length = len(pixels) if data_length is None else data_length
    header = signature + struct.pack(
        "<IIiiii",
        width,
        height,
        bpp,
        row_stride,
        data_offset,
        length,
    ) + b"\x00" * 4
    if padding_before is None:
        gap = b"\x00" * max(0, data_offset - len(header))
    else:
        gap = padding_before
    return header + gap + pixels


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("OPF")
    assert decoder is not None
    assert isinstance(decoder, HCSystemOpfImageDecoder)
    assert decoder.tag == "OPF"
    assert decoder.extensions == ("opf",)
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = HCSystemOpfImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"OPF " + b"\x00" * 16))  # < 32 bytes
    assert not decoder.probe(
        BinaryReader(_make_opf(1, 1, 32, b"\x00" * 4, signature=b"NOPE"))
    )
    assert not decoder.probe(
        BinaryReader(_make_opf(1, 1, 16, b"\x00" * 2))
    )
    assert not decoder.probe(
        BinaryReader(_make_opf(1, 1, 32, b"\x00" * 4, data_offset=0x10))
    )


def test_invalid_signature_and_header_fields_raise() -> None:
    decoder = HCSystemOpfImageDecoder()

    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"OPF \x01\x00\x00\x00"))

    bad_sig = _make_opf(1, 1, 32, b"\x00" * 4, signature=b"BAD!")
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(bad_sig))

    bad_bpp = _make_opf(1, 1, 16, b"\x00" * 2)
    with pytest.raises(CorruptArchiveError, match="color depth"):
        decoder.read_meta(BinaryReader(bad_bpp))

    bad_offset = _make_opf(1, 1, 32, b"\x00" * 4, data_offset=0x1C)
    with pytest.raises(CorruptArchiveError, match="data offset"):
        decoder.read_meta(BinaryReader(bad_offset))

    bad_length = _make_opf(1, 1, 32, b"\x00" * 4, data_length=0)
    with pytest.raises(CorruptArchiveError, match="data length"):
        decoder.read_meta(BinaryReader(bad_length))

    bad_stride = _make_opf(2, 1, 32, b"\x00" * 8, stride=4)
    with pytest.raises(CorruptArchiveError, match="stride"):
        decoder.read_meta(BinaryReader(bad_stride))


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
    decoder = HCSystemOpfImageDecoder()
    data = _make_opf(width, height, 32, b"\x00" * 16, stride=max(4, width * 4))
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(data))


def test_out_of_bounds_and_short_data_raise() -> None:
    decoder = HCSystemOpfImageDecoder()

    # Declared data_length smaller than required stride * (h - 1) + w * channels
    short_declared = _make_opf(2, 2, 24, b"\x00" * 12, stride=8, data_length=12)
    with pytest.raises(CorruptArchiveError, match="smaller than required"):
        decoder.read_meta(BinaryReader(short_declared))

    # Declared data_offset + data_length past EOF
    past_eof = _make_opf(2, 2, 32, b"\x00" * 12, data_length=16)
    with pytest.raises(CorruptArchiveError, match="exceeds stream length"):
        decoder.decode(BinaryReader(past_eof))


def test_decode_32bpp_with_offset_and_padding_and_encode_png() -> None:
    decoder = HCSystemOpfImageDecoder()
    # 2x2 BGRA32 with 12-byte stride (4 bytes padding per row) and extra gap after header
    row0 = bytes([255, 0, 0, 255, 0, 255, 0, 128]) + b"\xde\xad\xbe\xef"
    row1 = bytes([0, 0, 255, 64, 200, 150, 100, 0]) + b"\xca\xfe\xba\xbe"
    expected_rgba = bytes(
        [
            0, 0, 255, 255,
            0, 255, 0, 128,
            255, 0, 0, 64,
            100, 150, 200, 0,
        ]
    )
    blob = _make_opf(2, 2, 32, row0 + row1, stride=12, data_offset=0x28)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "OPF"

    img = decoder.decode(reader)
    assert img.width == 2
    assert img.height == 2
    assert img.mode == "RGBA"
    assert img.pixels == expected_rgba

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type = struct.unpack(">I4s", png[8:16])
    assert (ihdr_len, ihdr_type) == (13, b"IHDR")
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (2, 2, 8, 6)

    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    scanlines = zlib.decompress(png[41 : 41 + idat_len])
    assert scanlines == b"\x00" + expected_rgba[:8] + b"\x00" + expected_rgba[8:]


def test_decode_24bpp_and_encode_png() -> None:
    decoder = HCSystemOpfImageDecoder()
    # 2x2 BGR24 with 8-byte stride (2 bytes padding per row)
    row0 = bytes([255, 0, 0, 0, 255, 0]) + b"\xaa\xbb"
    row1 = bytes([0, 0, 255, 50, 100, 150]) + b"\xcc\xdd"
    expected_rgb = bytes(
        [
            0, 0, 255,
            0, 255, 0,
            255, 0, 0,
            150, 100, 50,
        ]
    )
    blob = _make_opf(2, 2, 24, row0 + row1, stride=8)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "OPF"

    img = decoder.decode(reader)
    assert img.mode == "RGB"
    assert img.pixels == expected_rgb

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (2, 2, 8, 2)
