"""Integration tests for the native Hypatia WBM image decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.hypatia_wbm import HypatiaWbmDecoder
from garex.errors import CorruptArchiveError


def _make_wbm(width: int, height: int, pixels: bytes, reserved: int = 0) -> bytes:
    header = struct.pack("<4sHHI", b"!WBM", width, height, reserved)
    return header + pixels


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("WBM/HYPATIA")
    assert decoder is not None
    assert isinstance(decoder, HypatiaWbmDecoder)
    assert decoder.tag == "WBM/HYPATIA"
    assert decoder.extensions == ("wbm",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = HypatiaWbmDecoder()
    valid = _make_wbm(2, 2, bytes([0, 64, 128, 255]))
    assert decoder.probe(BinaryReader(valid)) is True

    detected = probe_native_image(BinaryReader(valid))
    assert isinstance(detected, HypatiaWbmDecoder)

    assert decoder.probe(BinaryReader(b"!WBM")) is False
    assert decoder.probe(BinaryReader(b"?WBM" + b"\x00" * 8)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_and_decode_grayscale_pixels() -> None:
    width, height = 4, 3
    pixels = bytes(range(width * height))
    data = _make_wbm(width, height, pixels, reserved=0xDEADBEEF)

    decoder = HypatiaWbmDecoder()
    reader = BinaryReader(data, name="sample.wbm")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 8
    assert meta.format == "WBM/HYPATIA"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "L"
    assert decoded.pixels == pixels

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


def test_decode_with_sidecar_data_act_palette(tmp_path: Path) -> None:
    palette = bytearray(256 * 3)
    palette[0:3] = bytes([10, 20, 30])
    palette[3:6] = bytes([200, 100, 50])
    palette[6:9] = bytes([0, 255, 128])
    palette[9:12] = bytes([255, 255, 0])
    (tmp_path / "data.act").write_bytes(bytes(palette))

    wbm_path = tmp_path / "sprite.wbm"
    wbm_path.write_bytes(_make_wbm(2, 2, bytes([0, 1, 2, 3])))

    decoder = HypatiaWbmDecoder()
    with BinaryReader.open_file(wbm_path) as reader:
        decoded = decoder.decode(reader)

    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        10, 20, 30,
        200, 100, 50,
        0, 255, 128,
        255, 255, 0,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert png_w == 2
    assert png_h == 2
    assert bit_depth == 8
    assert color_type == 2  # Truecolor RGB


def test_truncated_sidecar_palette_raises(tmp_path: Path) -> None:
    (tmp_path / "data.act").write_bytes(b"\x00" * 100)
    wbm_path = tmp_path / "sprite.wbm"
    wbm_path.write_bytes(_make_wbm(1, 1, b"\x00"))

    decoder = HypatiaWbmDecoder()
    with BinaryReader.open_file(wbm_path) as reader:
        with pytest.raises(CorruptArchiveError):
            decoder.decode(reader)


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"!WBM\x01\x00\x01\x00",  # truncated header
        _make_wbm(1, 1, b"\x00").replace(b"!WBM", b"BAD!", 1),  # bad signature
        _make_wbm(0, 4, b""),  # zero width
        _make_wbm(4, 0, b""),  # zero height
        _make_wbm(MAX_IMAGE_DIM + 1, 1, b""),  # exceeds MAX_IMAGE_DIM
        _make_wbm(4, 4, b"\x00" * 15),  # truncated pixel buffer
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = HypatiaWbmDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.wbm"))
