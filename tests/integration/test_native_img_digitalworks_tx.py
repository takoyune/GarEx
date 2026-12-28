"""Integration tests for the pure-Python Digital Works TX image decoder."""

from __future__ import annotations

import struct
import zlib

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import encode_png, get_native_image_decoder
from garex.backends.native.images.digitalworks_tx import DigitalWorksTxImageDecoder
from garex.errors import CorruptArchiveError

_BLOCK = 256


def _make_header(
    w_blocks: int,
    h_blocks: int,
    bytes_per_pixel: int,
    *,
    signature: bytes = b"TX",
    padding: bytes = b"\x00" * 9,
) -> bytes:
    return signature + struct.pack("<HHB", w_blocks, h_blocks, bytes_per_pixel) + padding


def _build_tx(
    w_blocks: int,
    h_blocks: int,
    bytes_per_pixel: int,
    block_data: bytes,
    palette_bgra: bytes = b"",
) -> bytes:
    return _make_header(w_blocks, h_blocks, bytes_per_pixel) + block_data + palette_bgra


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("TX")
    assert decoder is not None
    assert isinstance(decoder, DigitalWorksTxImageDecoder)
    assert decoder.tag == "TX"
    assert decoder.extensions == ("tmx", "tx")
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = DigitalWorksTxImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"TX\x01\x00\x01\x00\x04"))  # < 16 bytes
    assert not decoder.probe(BinaryReader(_make_header(1, 1, 4, signature=b"NO")))
    assert not decoder.probe(BinaryReader(_make_header(1, 1, 0)))
    assert not decoder.probe(BinaryReader(_make_header(1, 1, 5)))
    assert not decoder.probe(BinaryReader(_make_header(0, 1, 4)))
    assert not decoder.probe(BinaryReader(_make_header(1, 0, 4)))
    assert decoder.probe(BinaryReader(_make_header(1, 1, 1)))
    assert decoder.probe(BinaryReader(_make_header(2, 1, 3)))
    assert decoder.probe(BinaryReader(_make_header(3, 2, 4)))


def test_invalid_signature_and_truncated_header_raise() -> None:
    decoder = DigitalWorksTxImageDecoder()
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(_make_header(1, 1, 4, signature=b"XX")))
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"TX\x01\x00\x01\x00"))


@pytest.mark.parametrize("bpp", [0, 5, 255])
def test_invalid_bpp_raises(bpp: int) -> None:
    decoder = DigitalWorksTxImageDecoder()
    with pytest.raises(CorruptArchiveError, match="bytes per pixel"):
        decoder.read_meta(BinaryReader(_make_header(1, 1, bpp)))


@pytest.mark.parametrize(
    ("w_blocks", "h_blocks"),
    [
        (0, 1),
        (1, 0),
        (65, 1),  # 16640 > MAX_IMAGE_DIM (16384)
        (40, 40),  # 10240 * 10240 > MAX_IMAGE_PIXELS
    ],
)
def test_invalid_dimensions_raise(w_blocks: int, h_blocks: int) -> None:
    decoder = DigitalWorksTxImageDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(_make_header(w_blocks, h_blocks, 4)))


def test_unsupported_16bpp_and_truncated_data_raise() -> None:
    decoder = DigitalWorksTxImageDecoder()
    meta = decoder.read_meta(BinaryReader(_make_header(1, 1, 2)))
    assert meta.bpp == 16
    with pytest.raises(CorruptArchiveError, match="unsupported 16-bit"):
        decoder.decode(BinaryReader(_make_header(1, 1, 2)))

    # Missing pixel bytes for 24-bit 256x256
    with pytest.raises(CorruptArchiveError, match="truncated image data"):
        decoder.decode(BinaryReader(_make_header(1, 1, 3) + b"\x00" * 16))

    # Full 8-bit pixels but missing/truncated palette
    pixels_8 = b"\x00" * (_BLOCK * _BLOCK)
    with pytest.raises(CorruptArchiveError, match="truncated image data"):
        decoder.decode(BinaryReader(_build_tx(1, 1, 1, pixels_8, b"\x00" * 512)))


def test_decode_8bpp_indexed_with_bgra_palette_and_png() -> None:
    decoder = DigitalWorksTxImageDecoder()
    indices = bytearray(_BLOCK * _BLOCK)
    indices[0] = 1  # top-left
    indices[1] = 2  # (1, 0)
    indices[_BLOCK] = 2  # (0, 1)

    palette = bytearray(256 * 4)
    # Index 0: transparent black
    palette[4:8] = bytes([255, 0, 0, 200])  # BGRA -> RGBA (0, 0, 255, 200)
    palette[8:12] = bytes([0, 255, 128, 255])  # BGRA -> RGBA (128, 255, 0, 255)

    blob = _build_tx(1, 1, 1, bytes(indices), bytes(palette))
    reader = BinaryReader(blob)

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (_BLOCK, _BLOCK, 8, "TX")

    img = decoder.decode(reader)
    assert (img.width, img.height, img.mode) == (_BLOCK, _BLOCK, "RGBA")
    assert img.pixels[0:4] == bytes([0, 0, 255, 200])
    assert img.pixels[4:8] == bytes([128, 255, 0, 255])
    assert img.pixels[_BLOCK * 4 : _BLOCK * 4 + 4] == bytes([128, 255, 0, 255])
    assert img.pixels[8:12] == bytes([0, 0, 0, 0])

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type = struct.unpack(">I4s", png[8:16])
    assert (ihdr_len, ihdr_type) == (13, b"IHDR")
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (_BLOCK, _BLOCK, 8, 6)


def test_decode_24bpp_multiblock_and_encode_png() -> None:
    """Verify 2x1 block layout (512x256) BGR24 -> RGB24 reassembly."""
    decoder = DigitalWorksTxImageDecoder()
    block_size_bytes = _BLOCK * _BLOCK * 3
    block0 = bytearray(block_size_bytes)
    block1 = bytearray(block_size_bytes)

    # Top-left pixel of block 0: BGR (10, 20, 30) -> RGB (30, 20, 10)
    block0[0:3] = bytes([10, 20, 30])
    # Top-left pixel of block 1 (x=256, y=0): BGR (40, 50, 60) -> RGB (60, 50, 40)
    block1[0:3] = bytes([40, 50, 60])
    # Bottom-right pixel of block 1 (x=511, y=255): BGR (70, 80, 90) -> RGB (90, 80, 70)
    block1[-3:] = bytes([70, 80, 90])

    blob = _build_tx(2, 1, 3, bytes(block0) + bytes(block1))
    reader = BinaryReader(blob)

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (512, 256, 24, "TX")

    img = decoder.decode(reader)
    assert (img.width, img.height, img.mode) == (512, 256, "RGB")
    assert img.pixels[0:3] == bytes([30, 20, 10])
    assert img.pixels[_BLOCK * 3 : _BLOCK * 3 + 3] == bytes([60, 50, 40])
    assert img.pixels[-3:] == bytes([90, 80, 70])

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (512, 256, 8, 2)
    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    scanlines = zlib.decompress(png[41 : 41 + idat_len])
    assert scanlines[0] == 0
    assert scanlines[1:4] == bytes([30, 20, 10])
    assert scanlines[1 + _BLOCK * 3 : 4 + _BLOCK * 3] == bytes([60, 50, 40])


def test_decode_32bpp_bgra_and_encode_png() -> None:
    decoder = DigitalWorksTxImageDecoder()
    block = bytearray(_BLOCK * _BLOCK * 4)
    # Top-left: BGRA (1, 2, 3, 128) -> RGBA (3, 2, 1, 128)
    block[0:4] = bytes([1, 2, 3, 128])
    # Second row first pixel: BGRA (10, 20, 30, 255) -> RGBA (30, 20, 10, 255)
    row_stride = _BLOCK * 4
    block[row_stride : row_stride + 4] = bytes([10, 20, 30, 255])

    blob = _build_tx(1, 1, 4, bytes(block))
    reader = BinaryReader(blob)

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (_BLOCK, _BLOCK, 32, "TX")

    img = decoder.decode(reader)
    assert (img.width, img.height, img.mode) == (_BLOCK, _BLOCK, "RGBA")
    assert img.pixels[0:4] == bytes([3, 2, 1, 128])
    assert img.pixels[row_stride : row_stride + 4] == bytes([30, 20, 10, 255])

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (_BLOCK, _BLOCK, 8, 6)
