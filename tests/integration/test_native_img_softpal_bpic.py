"""Integration tests for the pure-Python Softpal BPIC image decoder."""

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
from garex.backends.native.images.softpal_bpic import SoftpalBpicImageDecoder
from garex.errors import CorruptArchiveError


def _make_bpic(
    width: int,
    height: int,
    pixel_size: int,
    pixels: bytes,
    *,
    signature: bytes = b"BPIC",
) -> bytes:
    return signature + struct.pack("<IIi", width, height, pixel_size) + pixels


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("BPIC")
    assert decoder is not None
    assert isinstance(decoder, SoftpalBpicImageDecoder)
    assert decoder.tag == "BPIC"
    assert decoder.extensions == ("bpic",)
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = SoftpalBpicImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"BPIC\x01\x00\x00\x00"))  # < 16 bytes
    assert not decoder.probe(BinaryReader(_make_bpic(1, 1, 4, b"\x00" * 4, signature=b"NOPE")))
    assert not decoder.probe(BinaryReader(_make_bpic(1, 1, 2, b"\x00" * 2)))
    assert not decoder.probe(BinaryReader(_make_bpic(1, 1, -4, b"\x00" * 4)))


def test_invalid_signature_and_pixel_size_raise() -> None:
    decoder = SoftpalBpicImageDecoder()
    bad_sig = _make_bpic(1, 1, 4, b"\x00" * 4, signature=b"XXXX")
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(bad_sig))

    for bad_ps in (0, 2, 5, -1):
        bad_data = _make_bpic(1, 1, bad_ps, b"")
        with pytest.raises(CorruptArchiveError, match="pixel_size"):
            decoder.read_meta(BinaryReader(bad_data))


def test_truncated_header_raises() -> None:
    decoder = SoftpalBpicImageDecoder()
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"BPIC\x02\x00\x00\x00\x02\x00"))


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
    decoder = SoftpalBpicImageDecoder()
    data = _make_bpic(width, height, 4, b"")
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(data))


def test_truncated_pixel_data_raises() -> None:
    decoder = SoftpalBpicImageDecoder()
    data = _make_bpic(2, 2, 4, b"\x01\x02\x03\xff" * 3)  # expects 16, has 12
    with pytest.raises(CorruptArchiveError, match="truncated pixel data"):
        decoder.decode(BinaryReader(data))


def test_decode_gray8_and_encode_png() -> None:
    decoder = SoftpalBpicImageDecoder()
    pixels = bytes([0, 85, 170, 255])
    blob = _make_bpic(2, 2, 1, pixels)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True
    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 8, "BPIC")

    img = decoder.decode(reader)
    assert (img.width, img.height, img.mode, img.pixels) == (2, 2, "L", pixels)

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (2, 2, 8, 0)
    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    assert zlib.decompress(png[41 : 41 + idat_len]) == (
        b"\x00" + pixels[:2] + b"\x00" + pixels[2:]
    )


def test_decode_rgb24_and_encode_png() -> None:
    decoder = SoftpalBpicImageDecoder()
    # Reference swaps R<->B to produce Bgr24, so stored bytes are R, G, B.
    pixels_rgb = bytes(
        [
            255, 0, 0,
            0, 255, 0,
            0, 0, 255,
            10, 20, 30,
        ]
    )
    blob = _make_bpic(2, 2, 3, pixels_rgb)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True
    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 24, "BPIC")

    img = decoder.decode(reader)
    assert (img.width, img.height, img.mode, img.pixels) == (2, 2, "RGB", pixels_rgb)

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (2, 2, 8, 2)
    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    assert zlib.decompress(png[41 : 41 + idat_len]) == (
        b"\x00" + pixels_rgb[:6] + b"\x00" + pixels_rgb[6:]
    )


def test_decode_rgba32_and_encode_png() -> None:
    decoder = SoftpalBpicImageDecoder()
    # Reference swaps R<->B to produce Bgra32, so stored bytes are R, G, B, A.
    pixels_rgba = bytes(
        [
            255, 0, 0, 255,
            0, 255, 0, 128,
            0, 0, 255, 64,
            100, 150, 200, 0,
        ]
    )
    blob = _make_bpic(2, 2, 4, pixels_rgba)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True
    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 32, "BPIC")

    img = decoder.decode(reader)
    assert (img.width, img.height, img.mode, img.pixels) == (2, 2, "RGBA", pixels_rgba)

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (2, 2, 8, 6)
    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    assert zlib.decompress(png[41 : 41 + idat_len]) == (
        b"\x00" + pixels_rgba[:8] + b"\x00" + pixels_rgba[8:]
    )
