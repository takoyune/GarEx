"""Integration tests for the native KScript KGP (GRPH) image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.kscript_kgp import KScriptKgpDecoder
from garex.errors import CorruptArchiveError


def _make_kgp(
    png_bytes: bytes,
    *,
    key_a: int = 0x5A,
    key_b: int = 0xA5,
    has_extra: bool = False,
    extra_size: int = 0,
    offset_x: int = 0,
    offset_y: int = 0,
    data_length: int | None = None,
    signature: bytes = b"GRPH",
) -> bytes:
    key = (key_a ^ key_b) & 0xFF
    encoded_png = bytes(b ^ key for b in png_bytes)
    length = len(encoded_png) if data_length is None else data_length
    if not has_extra:
        header = struct.pack(
            "<4sBBHiB3sI",
            signature,
            key_a & 0xFF,
            key_b & 0xFF,
            0,
            length,
            0,
            b"\x00\x00\x00",
            0,
        )
        return header + encoded_png

    header = struct.pack(
        "<4sBBHiB3siii",
        signature,
        key_a & 0xFF,
        key_b & 0xFF,
        0,
        length,
        1,
        b"\x00\x00\x00",
        extra_size,
        offset_x,
        offset_y,
    )
    pad_len = max(0, 0x14 + (extra_size // 0x10) * 0x18 - len(header))
    return header + (b"\xCC" * pad_len) + encoded_png


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("KGP")
    assert decoder is not None
    assert isinstance(decoder, KScriptKgpDecoder)
    assert decoder.tag == "KGP"
    assert decoder.extensions == ("kgp",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = KScriptKgpDecoder()
    png = encode_png(DecodedImage(2, 2, "RGB", b"\xff\x00\x00" * 4))
    valid = _make_kgp(png)

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), KScriptKgpDecoder)

    assert decoder.probe(BinaryReader(b"GRPH")) is False
    assert decoder.probe(BinaryReader(b"GRPX" + b"\x00" * 24)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_read_meta_decode_and_reencode_basic_rgb() -> None:
    width, height = 3, 2
    pixels = bytes(
        [
            255, 0, 0, 0, 255, 0, 0, 0, 255,
            10, 20, 30, 40, 50, 60, 200, 210, 220,
        ]
    )
    src_png = encode_png(DecodedImage(width, height, "RGB", pixels))
    data = _make_kgp(src_png, key_a=0x33, key_b=0x99)

    decoder = KScriptKgpDecoder()
    reader = BinaryReader(data, name="sample.kgp")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 24
    assert meta.format == "KGP"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "RGB"
    assert decoded.pixels == pixels
    assert decoded.offset_x == 0
    assert decoded.offset_y == 0

    out_png = encode_png(decoded)
    assert out_png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", out_png[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert png_w == width
    assert png_h == height
    assert bit_depth == 8
    assert color_type == 2  # Truecolor RGB


def test_read_meta_and_decode_with_extra_header_and_offsets() -> None:
    width, height = 2, 2
    pixels = bytes(
        [
            255, 10, 20, 128,
            0, 255, 40, 255,
            15, 30, 255, 64,
            90, 90, 90, 0,
        ]
    )
    src_png = encode_png(DecodedImage(width, height, "RGBA", pixels))
    data = _make_kgp(
        src_png,
        key_a=0x11,
        key_b=0x11,  # zero XOR key
        has_extra=True,
        extra_size=0x20,  # data_offset = 0x14 + 2 * 0x18 = 0x44
        offset_x=120,
        offset_y=-45,
    )

    decoder = KScriptKgpDecoder()
    reader = BinaryReader(data, name="sprite.kgp")

    meta = decoder.read_meta(reader)
    assert meta.width == width
    assert meta.height == height
    assert meta.bpp == 32
    assert meta.format == "KGP"
    assert meta.offset_x == 120
    assert meta.offset_y == -45

    decoded = decoder.decode(reader)
    assert decoded.width == width
    assert decoded.height == height
    assert decoded.mode == "RGBA"
    assert decoded.pixels == pixels
    assert decoded.offset_x == 120
    assert decoded.offset_y == -45


def test_corrupt_inputs_raise() -> None:
    decoder = KScriptKgpDecoder()
    valid_png = encode_png(DecodedImage(2, 2, "RGB", b"\x01\x02\x03" * 4))

    bad_cases = [
        b"",
        b"GRPH" + b"\x00" * 16,  # truncated header
        _make_kgp(valid_png, signature=b"BAD!"),  # invalid signature
        _make_kgp(valid_png, data_length=-1),  # negative data_length
        _make_kgp(valid_png, data_length=len(valid_png) + 10),  # truncated payload
        _make_kgp(valid_png, has_extra=True, extra_size=-16),  # negative extra_size
        _make_kgp(
            valid_png, has_extra=True, extra_size=0x200
        )[:0x30],  # data_offset beyond EOF
        _make_kgp(b"NOTAPNG!0123456789"),  # bad embedded PNG signature
        _make_kgp(valid_png, key_a=0x10, key_b=0x20)[:0x1A],  # truncated PNG sig
        _make_kgp(
            valid_png[:16]
            + struct.pack(">IIBBBBB", 0, 2, 8, 2, 0, 0, 0)
            + valid_png[29:]
        ),  # zero width (CRC + dim invalid)
    ]

    for bad_data in bad_cases:
        with pytest.raises(CorruptArchiveError):
            decoder.decode(BinaryReader(bad_data, name="bad.kgp"))
