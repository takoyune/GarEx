"""Integration tests for the pure-Python SAS5 IAR/IMAGE decoder."""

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
from garex.backends.native.images.sas5_iar import Sas5IarImageDecoder
from garex.errors import CorruptArchiveError


def _make_iar(
    width: int,
    height: int,
    bpp: int,
    pixels: bytes,
    *,
    signature: bytes = b"IAR\x00",
    engine_tag: bytes = b"SAS5",
    offset_x: int = 0,
    offset_y: int = 0,
    stride: int | None = None,
    palette: bytes = b"",
    palette_size: int | None = None,
    image_size: int | None = None,
) -> bytes:
    row_stride = width * max(1, bpp // 8) if stride is None else stride
    pal_len = len(palette) if palette_size is None else palette_size
    img_len = len(pixels) if image_size is None else image_size
    header = (
        signature
        + engine_tag
        + struct.pack(
            "<IIiiiiii",
            width,
            height,
            offset_x,
            offset_y,
            bpp,
            row_stride,
            pal_len,
            img_len,
        )
    )
    return header + palette + pixels


def _verify_png(png: bytes, width: int, height: int, color_type: int, expected_pixels: bytes, channels: int) -> None:
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type = struct.unpack(">I4s", png[8:16])
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    w, h, bit_depth, ct = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, ct) == (width, height, 8, color_type)

    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    scanlines = zlib.decompress(png[41 : 41 + idat_len])
    row_len = width * channels
    expected_scanlines = b"".join(
        b"\x00" + expected_pixels[y * row_len : (y + 1) * row_len]
        for y in range(height)
    )
    assert scanlines == expected_scanlines


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("IAR/IMAGE")
    assert decoder is not None
    assert isinstance(decoder, Sas5IarImageDecoder)
    assert decoder.tag == "IAR/IMAGE"
    assert decoder.extensions == ()
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = Sas5IarImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"IAR\x00SAS5"))  # < 0x28 bytes
    assert not decoder.probe(BinaryReader(_make_iar(1, 1, 32, b"\x00" * 4, signature=b"BAD\x00")))
    assert not decoder.probe(BinaryReader(_make_iar(1, 1, 32, b"\x00" * 4, engine_tag=b"SAS4")))


def test_invalid_signature_and_header_raise() -> None:
    decoder = Sas5IarImageDecoder()
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"IAR\x00SAS5" + b"\x00" * 10))
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(_make_iar(1, 1, 32, b"\x00" * 4, signature=b"NOPE")))
    with pytest.raises(CorruptArchiveError, match="engine tag"):
        decoder.read_meta(BinaryReader(_make_iar(1, 1, 32, b"\x00" * 4, engine_tag=b"XXXX")))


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
    decoder = Sas5IarImageDecoder()
    data = _make_iar(width, height, 32, b"")
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(data))


def test_corrupt_bounds_and_fields_raise() -> None:
    decoder = Sas5IarImageDecoder()

    # Unsupported BPP
    with pytest.raises(CorruptArchiveError, match="unsupported bpp"):
        decoder.read_meta(BinaryReader(_make_iar(2, 2, 16, b"\x00" * 8)))

    # Stride smaller than row width * channels
    with pytest.raises(CorruptArchiveError, match="stride"):
        decoder.read_meta(BinaryReader(_make_iar(2, 2, 24, b"\x00" * 12, stride=5)))

    # Negative palette size
    with pytest.raises(CorruptArchiveError, match="palette size"):
        decoder.read_meta(BinaryReader(_make_iar(1, 1, 8, b"\x00", palette_size=-4)))

    # Negative image size
    with pytest.raises(CorruptArchiveError, match="image size"):
        decoder.read_meta(BinaryReader(_make_iar(1, 1, 8, b"\x00", image_size=-1)))

    # Declared image size smaller than required by dimensions/stride
    with pytest.raises(CorruptArchiveError, match="too small"):
        decoder.read_meta(BinaryReader(_make_iar(2, 2, 32, b"\x00" * 16, image_size=12)))

    # Truncated pixel payload compared to declared header sizes
    with pytest.raises(CorruptArchiveError, match="truncated payload"):
        decoder.decode(BinaryReader(_make_iar(2, 2, 32, b"\x00" * 10, image_size=16)))

    # Invalid palette size yielding color_size < 3
    with pytest.raises(CorruptArchiveError, match="palette size"):
        decoder.decode(BinaryReader(_make_iar(1, 1, 8, b"\x00", palette=b"\x00" * 0x200)))


def test_decode_32bpp_bgra_with_offsets_and_stride_and_encode_png() -> None:
    decoder = Sas5IarImageDecoder()
    # 2x2 BGRA with 2 bytes row padding (stride = 10)
    row0 = bytes([255, 0, 0, 255, 0, 255, 0, 128]) + b"\xAA\xBB"
    row1 = bytes([0, 0, 255, 64, 200, 150, 100, 0]) + b"\xCC\xDD"
    expected_rgba = bytes(
        [
            0, 0, 255, 255,
            0, 255, 0, 128,
            255, 0, 0, 64,
            100, 150, 200, 0,
        ]
    )
    blob = _make_iar(2, 2, 32, row0 + row1, offset_x=12, offset_y=-7, stride=10)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True
    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 32, "IAR/IMAGE")
    assert (meta.offset_x, meta.offset_y) == (-12, 7)

    img = decoder.decode(reader)
    assert (img.width, img.height, img.mode) == (2, 2, "RGBA")
    assert (img.offset_x, img.offset_y) == (-12, 7)
    assert img.pixels == expected_rgba

    _verify_png(encode_png(img), 2, 2, 6, expected_rgba, 4)


def test_decode_24bpp_bgr_and_encode_png() -> None:
    decoder = Sas5IarImageDecoder()
    # 2x1 BGR -> RGB
    raw_bgr = bytes([10, 20, 30, 40, 50, 60])
    expected_rgb = bytes([30, 20, 10, 60, 50, 40])
    # Include 2 bytes padding in stride
    blob = _make_iar(2, 1, 24, raw_bgr + b"\x00\x00", stride=8, offset_x=0, offset_y=5)
    reader = BinaryReader(blob)

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.offset_y) == (2, 1, 24, -5)

    img = decoder.decode(reader)
    assert img.mode == "RGB"
    assert img.pixels == expected_rgb
    _verify_png(encode_png(img), 2, 1, 2, expected_rgb, 3)


def test_decode_8bpp_gray_and_encode_png() -> None:
    decoder = Sas5IarImageDecoder()
    raw_gray = bytes([0, 64, 128, 255])
    blob = _make_iar(2, 2, 8, raw_gray)
    reader = BinaryReader(blob)

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp) == (2, 2, 8)

    img = decoder.decode(reader)
    assert img.mode == "L"
    assert img.pixels == raw_gray
    _verify_png(encode_png(img), 2, 2, 0, raw_gray, 1)


@pytest.mark.parametrize("color_size", [3, 4])
def test_decode_8bpp_indexed_palette_and_encode_png(color_size: int) -> None:
    decoder = Sas5IarImageDecoder()
    palette = bytearray(256 * color_size)
    # Index 0: BGR(0, 0, 255) -> RGB(255, 0, 0)
    palette[0:3] = bytes([0, 0, 255])
    # Index 1: BGR(255, 0, 0) -> RGB(0, 0, 255)
    palette[color_size : color_size + 3] = bytes([255, 0, 0])
    # Index 2: BGR(10, 200, 30) -> RGB(30, 200, 10)
    palette[2 * color_size : 2 * color_size + 3] = bytes([10, 200, 30])

    indices = bytes([0, 1, 2, 0])
    expected_rgb = bytes(
        [
            255, 0, 0,
            0, 0, 255,
            30, 200, 10,
            255, 0, 0,
        ]
    )
    blob = _make_iar(2, 2, 8, indices, palette=bytes(palette))
    reader = BinaryReader(blob)

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp) == (2, 2, 8)

    img = decoder.decode(reader)
    assert img.mode == "RGB"
    assert img.pixels == expected_rgb
    _verify_png(encode_png(img), 2, 2, 2, expected_rgb, 3)
