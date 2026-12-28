"""Integration tests for the pure-Python Malie MGF image decoder."""

from __future__ import annotations

import struct
import zlib

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.errors import CorruptArchiveError

_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_MGF_SIG = b"MalieGF\x00"


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _to_mgf(png_bytes: bytes, *, header: bytes = _MGF_SIG) -> bytes:
    assert png_bytes.startswith(_PNG_SIG)
    assert len(header) == 8
    return header + png_bytes[8:]


class TestMalieMgfRegistration:
    def test_registered_and_discoverable(self) -> None:
        dec = get_native_image_decoder("MGF")
        assert dec is not None
        assert dec.tag == "MGF"
        assert dec.kind == "image"
        assert dec.extensions == ("mgf",)
        assert dec.aliases == ()

    def test_case_insensitive_lookup(self) -> None:
        assert get_native_image_decoder("mgf") is get_native_image_decoder("MGF")


class TestMalieMgfProbeAndValidation:
    def test_probe_accepts_valid_mgf(self) -> None:
        img = DecodedImage(width=2, height=1, mode="RGB", pixels=b"\xff\x00\x00\x00\xff\x00")
        mgf = _to_mgf(encode_png(img))
        dec = get_native_image_decoder("MGF")
        assert dec is not None
        assert dec.probe(BinaryReader(mgf)) is True
        assert probe_native_image(BinaryReader(mgf)) is dec

    def test_probe_accepts_any_8th_byte_after_maliegf(self) -> None:
        img = DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x01\x02\x03")
        mgf = _to_mgf(encode_png(img), header=b"MalieGF\x01")
        dec = get_native_image_decoder("MGF")
        assert dec is not None
        assert dec.probe(BinaryReader(mgf)) is True

    def test_probe_rejects_standard_png_and_short_or_garbage(self) -> None:
        dec = get_native_image_decoder("MGF")
        assert dec is not None
        img = DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x01\x02\x03")
        assert dec.probe(BinaryReader(encode_png(img))) is False
        assert dec.probe(BinaryReader(b"NOTAMGF!")) is False
        assert dec.probe(BinaryReader(b"MalieGF")) is False

    def test_invalid_signature_raises(self) -> None:
        dec = get_native_image_decoder("MGF")
        assert dec is not None
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(_PNG_SIG + b"\x00" * 30))
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(b"BAD!"))
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(b"MalieGF"))

    def test_corrupt_bounds_and_dims_raise(self) -> None:
        dec = get_native_image_decoder("MGF")
        assert dec is not None

        # Zero width
        bad_zero = _MGF_SIG + _chunk(
            b"IHDR", struct.pack(">IIBBBBB", 0, 10, 8, 6, 0, 0, 0)
        )
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_zero))

        # Excessive dimensions
        bad_huge = _MGF_SIG + _chunk(
            b"IHDR", struct.pack(">IIBBBBB", 32768, 1, 8, 6, 0, 0, 0)
        )
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_huge))

        # Truncated chunk length exceeding remaining bytes
        truncated = _MGF_SIG + struct.pack(">I", 9999) + b"IHDR" + b"\x00" * 17
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(truncated))

        # Corrupt IHDR CRC
        img = DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x10\x20\x30")
        bad_crc = bytearray(_to_mgf(encode_png(img)))
        bad_crc[32] ^= 0xFF
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bytes(bad_crc)))

    def test_missing_iend_and_idat_raise(self) -> None:
        dec = get_native_image_decoder("MGF")
        assert dec is not None
        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
        no_iend = (
            _MGF_SIG
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(b"\x00\x01\x02\x03"))
        )
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(no_iend))

        no_idat = _MGF_SIG + _chunk(b"IHDR", ihdr) + _chunk(b"IEND", b"")
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(no_idat))


class TestMalieMgfDecodeAndEncode:
    def test_read_meta_decode_and_encode_png_rgba(self) -> None:
        pixels = bytes([
            255, 0, 0, 255,    0, 255, 0, 128,
            0, 0, 255, 64,     255, 255, 0, 0,
        ])
        src = DecodedImage(width=2, height=2, mode="RGBA", pixels=pixels)
        mgf = _to_mgf(encode_png(src))

        dec = get_native_image_decoder("MGF")
        assert dec is not None

        meta = dec.read_meta(BinaryReader(mgf))
        assert meta.width == 2
        assert meta.height == 2
        assert meta.bpp == 32
        assert meta.format == "MGF"

        decoded = dec.decode(BinaryReader(mgf))
        assert decoded.width == 2
        assert decoded.height == 2
        assert decoded.mode == "RGBA"
        assert decoded.pixels == pixels

        reencoded = encode_png(decoded)
        assert reencoded.startswith(_PNG_SIG)
        assert dec.decode(BinaryReader(_to_mgf(reencoded))).pixels == pixels

    def test_decode_rgb_and_grayscale(self) -> None:
        dec = get_native_image_decoder("MGF")
        assert dec is not None

        rgb = DecodedImage(
            width=2, height=1, mode="RGB", pixels=bytes([12, 34, 56, 78, 90, 123])
        )
        decoded_rgb = dec.decode(BinaryReader(_to_mgf(encode_png(rgb))))
        assert decoded_rgb.mode == "RGB"
        assert decoded_rgb.pixels == rgb.pixels

        gray = DecodedImage(width=3, height=1, mode="L", pixels=bytes([0, 128, 255]))
        mgf_l = _to_mgf(encode_png(gray))
        meta_l = dec.read_meta(BinaryReader(mgf_l))
        assert meta_l.bpp == 8
        assert meta_l.format == "MGF"
        decoded_l = dec.decode(BinaryReader(mgf_l))
        assert decoded_l.mode == "L"
        assert decoded_l.pixels == gray.pixels
