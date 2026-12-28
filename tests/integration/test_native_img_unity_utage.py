"""Integration tests for the native Unity/Utage (UTAGE) image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    DecodedImage,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.unity_utage import (
    UTAGE_KNOWN_KEY,
    UTAGE_PNG_SIGNATURE,
    UtageImageDecoder,
    utage_xor_transform,
)
from garex.errors import CorruptArchiveError, UnsupportedFormatError


def _make_synthetic_png(
    width: int = 2,
    height: int = 2,
    mode: str = "RGBA",
    pixels: bytes | None = None,
) -> bytes:
    channels = {"L": 1, "RGB": 3, "RGBA": 4}[mode]
    if pixels is None:
        pixels = bytes((i * 37) & 0xFF for i in range(width * height * channels))
    return encode_png(DecodedImage(width=width, height=height, mode=mode, pixels=pixels))


def _make_synthetic_jpeg_header(width: int, height: int, components: int = 3) -> bytes:
    sof0 = struct.pack(">BHHB", 8, height, width, components) + b"\x01\x11\x00" * components
    seg_len = len(sof0) + 2
    return b"\xff\xd8\xff\xe0\x00\x02" + b"\xff\xc0" + struct.pack(">H", seg_len) + sof0 + b"\xff\xd9"


def _encrypt_utage(data: bytes) -> bytes:
    return utage_xor_transform(data, UTAGE_KNOWN_KEY)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("UTAGE")
    assert decoder is not None
    assert isinstance(decoder, UtageImageDecoder)
    assert decoder.tag == "UTAGE"
    assert decoder.extensions == ()
    assert decoder.aliases == ()


def test_xor_cipher_is_self_inverse() -> None:
    sample = bytes(range(256))
    encrypted = utage_xor_transform(sample)
    assert utage_xor_transform(encrypted) == sample
    # Fixed points: 0x00 and key byte remain unchanged
    assert encrypted[0] == 0
    assert utage_xor_transform(UTAGE_KNOWN_KEY) == UTAGE_KNOWN_KEY


def test_png_signature_constant_matches_garbro() -> None:
    encrypted_png = _encrypt_utage(_make_synthetic_png(1, 1, "RGB", b"\x11\x22\x33"))
    sig = struct.unpack_from("<I", encrypted_png, 0)[0]
    assert sig == UTAGE_PNG_SIGNATURE == 0x323E3EC0


def test_probe_valid_and_invalid() -> None:
    decoder = UtageImageDecoder()
    enc_png = _encrypt_utage(_make_synthetic_png())
    enc_jpg = _encrypt_utage(_make_synthetic_jpeg_header(4, 3))

    assert decoder.probe(BinaryReader(enc_png)) is True
    assert isinstance(probe_native_image(BinaryReader(enc_png)), UtageImageDecoder)
    assert decoder.probe(BinaryReader(enc_jpg)) is True

    assert decoder.probe(BinaryReader(b"")) is False
    assert decoder.probe(BinaryReader(b"\xc0\x3e")) is False
    assert decoder.probe(BinaryReader(b"BAD!" + b"\x00" * 16)) is False


def test_read_meta_decode_and_encode_png_rgba() -> None:
    pixels = bytes(
        [
            255, 0, 0, 255,      0, 255, 0, 128,
            0, 0, 255, 255,      255, 255, 255, 0,
        ]
    )
    png_plain = _make_synthetic_png(2, 2, "RGBA", pixels)
    enc = _encrypt_utage(png_plain)

    decoder = UtageImageDecoder()
    reader = BinaryReader(enc, name="sprite.utage")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "UTAGE"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGBA"
    assert decoded.pixels == pixels

    reencoded = encode_png(decoded)
    assert reencoded.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, w, h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", reencoded[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (w, h, bit_depth, color_type) == (2, 2, 8, 6)


def test_read_meta_and_decode_png_rgb() -> None:
    pixels = bytes([10, 20, 30, 40, 50, 60])
    enc = _encrypt_utage(_make_synthetic_png(2, 1, "RGB", pixels))
    decoder = UtageImageDecoder()
    reader = BinaryReader(enc, name="rgb.utage")

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 1, 24, "UTAGE")

    decoded = decoder.decode(reader)
    assert (decoded.width, decoded.height, decoded.mode) == (2, 1, "RGB")
    assert decoded.pixels == pixels


def test_jpeg_read_meta_and_decode_unsupported() -> None:
    enc = _encrypt_utage(_make_synthetic_jpeg_header(64, 48, components=3))
    decoder = UtageImageDecoder()
    reader = BinaryReader(enc, name="photo.utage")

    meta = decoder.read_meta(reader)
    assert (meta.width, meta.height, meta.bpp, meta.format) == (64, 48, 24, "UTAGE")

    with pytest.raises(UnsupportedFormatError):
        decoder.decode(reader)


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"\xc0\x3e",  # truncated header
        b"NOT_UTAGE_DATA_AT_ALL",  # invalid signature
        _encrypt_utage(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" + b"\x00" * 4),  # truncated IHDR
        _encrypt_utage(
            b"\x89PNG\r\n\x1a\n"
            + struct.pack(">I4s", 13, b"IHDR")
            + struct.pack(">IIBBBBB", 0, 2, 8, 6, 0, 0, 0)
            + b"\x00\x00\x00\x00"
        ),  # zero width / bad CRC
        _encrypt_utage(_make_synthetic_jpeg_header(0, 10)),  # zero width JPEG
        _encrypt_utage(_make_synthetic_jpeg_header(MAX_IMAGE_DIM + 1, 1)),  # oversized JPEG
        _encrypt_utage(b"\xff\xd8\xff\xe0\x00\x10" + b"\x00" * 4),  # truncated JPEG segment
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = UtageImageDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.utage"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.utage"))
