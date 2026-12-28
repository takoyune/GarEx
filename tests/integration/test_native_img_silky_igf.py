"""Integration tests for the native Silky IGF image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.silky_igf import SilkyIgfDecoder
from garex.errors import CorruptArchiveError


def _lzss_encode_literals(data: bytes) -> bytes:
    """Encode raw bytes using all-literal Okumura LZSS flag bytes."""
    out = bytearray()
    for i in range(0, len(data), 8):
        chunk = data[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def _build_igf(
    width: int,
    height: int,
    pixels: bytes,
    *,
    bpp_flag: int = 0,
    packed: bool = False,
    unpacked_size: int | None = None,
    signature: bytes = b"ZEUS",
) -> bytes:
    flags = (bpp_flag & 0xFF) | (0x80000000 if packed else 0)
    unpacked = len(pixels) if unpacked_size is None else unpacked_size
    payload = _lzss_encode_literals(pixels) if packed else pixels
    header = signature + struct.pack("<IIiI", width, height, unpacked, flags)
    return header + payload


def test_registry_and_probe() -> None:
    dec = get_native_image_decoder("IGF")
    assert isinstance(dec, SilkyIgfDecoder)
    assert dec.tag == "IGF"
    assert ".igf" in dec.extensions
    assert dec.aliases == ()

    sample = _build_igf(1, 1, bytes([10, 20, 30, 255]))
    assert dec.probe(BinaryReader(sample))
    assert isinstance(probe_native_image(BinaryReader(sample)), SilkyIgfDecoder)
    assert not dec.probe(BinaryReader(b"NOPE" + b"\x00" * 16))
    assert not dec.probe(BinaryReader(b"ZEUS"))


def test_invalid_signature_and_corrupt_headers() -> None:
    dec = SilkyIgfDecoder()

    # Invalid signature
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_build_igf(1, 1, b"\x00" * 4, signature=b"BAD!")))

    # Truncated header
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(b"ZEUS\x01\x00\x00\x00"))

    # Invalid dimensions (0x0)
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_build_igf(0, 0, b"")))

    # Excessive dimensions (> MAX_IMAGE_DIM)
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_build_igf(20000, 10, b"")))

    # Unsupported bpp
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(_build_igf(2, 2, b"\x00" * 8, bpp_flag=16)))

    # Truncated raw pixel payload
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(_build_igf(2, 2, b"\x00" * 12, bpp_flag=32, packed=False)))

    # Packed with empty payload
    empty_packed = b"ZEUS" + struct.pack("<IIiI", 2, 1, 8, 0x80000020)
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(empty_packed))

    # Packed with undersized unpacked_size
    with pytest.raises(CorruptArchiveError):
        dec.decode(
            BinaryReader(
                _build_igf(2, 1, b"\x00" * 8, bpp_flag=32, packed=True, unpacked_size=4)
            )
        )

    # Packed with negative unpacked_size
    with pytest.raises(CorruptArchiveError):
        dec.decode(
            BinaryReader(
                _build_igf(2, 1, b"\x00" * 8, bpp_flag=32, packed=True, unpacked_size=-1)
            )
        )

    # Packed with truncated LZSS stream
    short_packed = b"ZEUS" + struct.pack("<IIiI", 2, 1, 8, 0x80000020) + _lzss_encode_literals(b"\x01\x02")
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(short_packed))


def test_decode_32bpp_default_flag_unpacked_and_png() -> None:
    # Bottom-up BGRA rows: row 0 (bottom), row 1 (top)
    bottom_row = bytes([0, 0, 255, 255, 0, 255, 0, 128])  # red, green(alpha=128)
    top_row = bytes([255, 0, 0, 200, 10, 20, 30, 255])  # blue(alpha=200), dark
    data = _build_igf(2, 2, bottom_row + top_row, bpp_flag=0, packed=False)

    dec = SilkyIgfDecoder()
    meta = dec.read_meta(BinaryReader(data))
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 32, "IGF")

    img = dec.decode(BinaryReader(data))
    assert (img.width, img.height, img.mode) == (2, 2, "RGBA")
    expected_rgba = bytes(
        [
            0, 0, 255, 200,
            30, 20, 10, 255,
            255, 0, 0, 255,
            0, 255, 0, 128,
        ]
    )
    assert img.pixels == expected_rgba

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png and b"IEND" in png


def test_decode_24bpp_packed() -> None:
    # Bottom-up BGR rows
    bottom_row = bytes([10, 20, 30, 40, 50, 60])
    top_row = bytes([100, 150, 200, 1, 2, 3])
    data = _build_igf(2, 2, bottom_row + top_row, bpp_flag=24, packed=True)

    dec = SilkyIgfDecoder()
    meta = dec.read_meta(BinaryReader(data))
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 24, "IGF")

    img = dec.decode(BinaryReader(data))
    assert (img.width, img.height, img.mode) == (2, 2, "RGB")
    expected_rgb = bytes(
        [
            200, 150, 100,
            3, 2, 1,
            30, 20, 10,
            60, 50, 40,
        ]
    )
    assert img.pixels == expected_rgb


def test_decode_8bpp_grayscale() -> None:
    # Bottom-up 8-bit grayscale
    bottom_row = bytes([10, 20])
    top_row = bytes([200, 250])
    data = _build_igf(2, 2, bottom_row + top_row, bpp_flag=8, packed=True)

    dec = SilkyIgfDecoder()
    meta = dec.read_meta(BinaryReader(data))
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 8, "IGF")

    img = dec.decode(BinaryReader(data))
    assert (img.width, img.height, img.mode) == (2, 2, "L")
    assert img.pixels == bytes([200, 250, 10, 20])

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png and b"IEND" in png
