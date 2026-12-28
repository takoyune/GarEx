"""Integration tests for the pure-Python Xuse/Eternal P/4AG image decoder."""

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
_P4AG_SIG = b"NG\r\n\x1a\n"


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _to_p4ag(png_bytes: bytes) -> bytes:
    assert png_bytes.startswith(_PNG_SIG)
    return png_bytes[2:]


class TestXuseP4agRegistration:
    def test_registered_and_discoverable(self) -> None:
        dec = get_native_image_decoder("P/4AG")
        assert dec is not None
        assert dec.tag == "P/4AG"
        assert dec.extensions == ()
        assert dec.aliases == ()

    def test_case_insensitive_lookup(self) -> None:
        assert get_native_image_decoder("p/4ag") is get_native_image_decoder("P/4AG")


class TestXuseP4agProbeAndValidation:
    def test_probe_accepts_valid_p4ag(self) -> None:
        img = DecodedImage(width=2, height=1, mode="RGB", pixels=b"\xff\x00\x00\x00\xff\x00")
        data = _to_p4ag(encode_png(img))
        dec = get_native_image_decoder("P/4AG")
        assert dec is not None
        assert dec.probe(BinaryReader(data)) is True
        assert probe_native_image(BinaryReader(data)) is dec

    def test_probe_rejects_standard_png_psm_and_garbage(self) -> None:
        dec = get_native_image_decoder("P/4AG")
        assert dec is not None
        img = DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x01\x02\x03")
        png = encode_png(img)
        assert dec.probe(BinaryReader(png)) is False
        assert dec.probe(BinaryReader(b"\xed" + png[1:])) is False
        assert dec.probe(BinaryReader(b"NG\r\n")) is False
        assert dec.probe(BinaryReader(b"BAD!")) is False

    def test_invalid_signature_raises(self) -> None:
        dec = get_native_image_decoder("P/4AG")
        assert dec is not None
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(_PNG_SIG + b"\x00" * 30))
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(b"BAD!"))
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(b"NG\r\n"))

    def test_corrupt_ihdr_dimensions_raises(self) -> None:
        dec = get_native_image_decoder("P/4AG")
        assert dec is not None
        bad_zero = _P4AG_SIG + _chunk(
            b"IHDR", struct.pack(">IIBBBBB", 0, 10, 8, 6, 0, 0, 0)
        )
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_zero))

        bad_huge = _P4AG_SIG + _chunk(
            b"IHDR", struct.pack(">IIBBBBB", 32768, 1, 8, 6, 0, 0, 0)
        )
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_huge))

    def test_corrupt_chunk_bounds_and_crc_raises(self) -> None:
        dec = get_native_image_decoder("P/4AG")
        assert dec is not None
        img = DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x10\x20\x30")
        p4ag = bytearray(_to_p4ag(encode_png(img)))
        # Flip last byte of IHDR CRC (6-byte magic + 4 len + 4 type + 13 data + 3)
        p4ag[30] ^= 0xFF
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bytes(p4ag)))

        # Truncated chunk length exceeding file size
        truncated = _P4AG_SIG + struct.pack(">I", 9999) + b"IHDR" + b"\x00" * 17
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(truncated))

    def test_missing_iend_and_idat_raises(self) -> None:
        dec = get_native_image_decoder("P/4AG")
        assert dec is not None
        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
        no_iend = (
            _P4AG_SIG
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(b"\x00\x01\x02\x03"))
        )
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(no_iend))

        no_idat = _P4AG_SIG + _chunk(b"IHDR", ihdr) + _chunk(b"IEND", b"")
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(no_idat))


class TestXuseP4agDecodeAndEncode:
    def test_roundtrip_rgba(self) -> None:
        pixels = bytes([
            255, 0, 0, 255,    0, 255, 0, 128,
            0, 0, 255, 64,     255, 255, 0, 0,
        ])
        src = DecodedImage(width=2, height=2, mode="RGBA", pixels=pixels)
        data = _to_p4ag(encode_png(src))

        dec = get_native_image_decoder("P/4AG")
        assert dec is not None

        meta = dec.read_meta(BinaryReader(data))
        assert meta.width == 2
        assert meta.height == 2
        assert meta.bpp == 32
        assert meta.format == "P/4AG"

        decoded = dec.decode(BinaryReader(data))
        assert decoded.width == 2
        assert decoded.height == 2
        assert decoded.mode == "RGBA"
        assert decoded.pixels == pixels

        reencoded = encode_png(decoded)
        assert reencoded.startswith(_PNG_SIG)
        assert dec.decode(BinaryReader(_to_p4ag(reencoded))).pixels == pixels

    def test_decode_rgb_and_grayscale(self) -> None:
        dec = get_native_image_decoder("P/4AG")
        assert dec is not None

        rgb = DecodedImage(
            width=2, height=1, mode="RGB", pixels=bytes([12, 34, 56, 78, 90, 123])
        )
        decoded_rgb = dec.decode(BinaryReader(_to_p4ag(encode_png(rgb))))
        assert decoded_rgb.mode == "RGB"
        assert decoded_rgb.pixels == rgb.pixels

        gray = DecodedImage(width=3, height=1, mode="L", pixels=bytes([0, 128, 255]))
        meta_l = dec.read_meta(BinaryReader(_to_p4ag(encode_png(gray))))
        assert meta_l.bpp == 8
        assert meta_l.format == "P/4AG"
        decoded_l = dec.decode(BinaryReader(_to_p4ag(encode_png(gray))))
        assert decoded_l.mode == "L"
        assert decoded_l.pixels == gray.pixels
