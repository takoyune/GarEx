"""Integration tests for the pure-Python PGA (Palette) obfuscated PNG decoder."""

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
_PGA_KEY = b"PGAECODE"


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _to_pga(png_bytes: bytes) -> bytes:
    """Encode standard PNG bytes into PGA format per ImagePGA.cs Write()."""
    assert png_bytes.startswith(_PNG_SIG)
    buf = bytearray(png_bytes)
    for i in range(8):
        buf[8 + i] ^= _PGA_KEY[i]
    buf[5:8] = b"PGA"
    return bytes(buf[5:])


def _build_pga_raw(
    width: int,
    height: int,
    bit_depth: int,
    color_type: int,
    raw_scanlines: bytes,
    *,
    extra_chunks: bytes = b"",
    interlace: int = 0,
) -> bytes:
    ihdr = struct.pack(
        ">IIBBBBB", width, height, bit_depth, color_type, 0, 0, interlace
    )
    idat = zlib.compress(raw_scanlines)
    png = (
        _PNG_SIG
        + _chunk(b"IHDR", ihdr)
        + extra_chunks
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )
    return _to_pga(png)


class TestPgaRegistration:
    def test_registered_and_discoverable(self) -> None:
        dec = get_native_image_decoder("PGA")
        assert dec is not None
        assert dec.tag == "PGA"
        assert dec.extensions == ("pga",)
        assert dec.aliases == ()

    def test_case_insensitive_lookup(self) -> None:
        assert get_native_image_decoder("pga") is get_native_image_decoder("PGA")


class TestPgaProbeAndValidation:
    def test_probe_accepts_valid_pga(self) -> None:
        img = DecodedImage(width=2, height=1, mode="RGB", pixels=b"\xff\x00\x00\x00\xff\x00")
        pga = _to_pga(encode_png(img))
        assert pga[:4] == b"PGAP"

        dec = get_native_image_decoder("PGA")
        assert dec is not None
        assert dec.probe(BinaryReader(pga)) is True
        assert probe_native_image(BinaryReader(pga)) is dec

    def test_probe_rejects_standard_png_psm_and_garbage(self) -> None:
        dec = get_native_image_decoder("PGA")
        assert dec is not None
        img = DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x01\x02\x03")
        png = encode_png(img)
        assert dec.probe(BinaryReader(png)) is False
        assert dec.probe(BinaryReader(b"\xed" + png[1:])) is False
        assert dec.probe(BinaryReader(b"NOTAPGA!")) is False
        assert dec.probe(BinaryReader(b"PGAP")) is False  # shorter than 11-byte header

    def test_invalid_signature_raises(self) -> None:
        dec = get_native_image_decoder("PGA")
        assert dec is not None
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(_PNG_SIG + b"\x00" * 30))
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(b"BAD!" + b"\x00" * 30))

    def test_truncated_header_and_ihdr_raise(self) -> None:
        dec = get_native_image_decoder("PGA")
        assert dec is not None
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(b"PGAP123"))
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(b"PGAP123"))
        # 11-byte header present, missing IHDR payload/CRC
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(b"PGAP\x00\x00\x00\x00\x00\x00\x00" + b"\x00" * 5))

    def test_corrupt_ihdr_dimensions_raise(self) -> None:
        dec = get_native_image_decoder("PGA")
        assert dec is not None
        # Zero width
        bad_zero_png = _PNG_SIG + _chunk(
            b"IHDR", struct.pack(">IIBBBBB", 0, 10, 8, 6, 0, 0, 0)
        )
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(_to_pga(bad_zero_png)))

        # Excessive dimensions
        bad_huge_png = _PNG_SIG + _chunk(
            b"IHDR", struct.pack(">IIBBBBB", 32768, 1, 8, 6, 0, 0, 0)
        )
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(_to_pga(bad_huge_png)))

    def test_corrupt_ihdr_crc_raises(self) -> None:
        dec = get_native_image_decoder("PGA")
        assert dec is not None
        img = DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x10\x20\x30")
        pga = bytearray(_to_pga(encode_png(img)))
        # Last byte of IHDR CRC sits at offset 11 + 13 + 3 = 27
        pga[27] ^= 0xFF
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bytes(pga)))
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(bytes(pga)))

    def test_corrupt_xor_header_raises(self) -> None:
        dec = get_native_image_decoder("PGA")
        assert dec is not None
        img = DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x10\x20\x30")
        pga = bytearray(_to_pga(encode_png(img)))
        # Corrupt the XORed "IHDR" chunk type byte
        pga[7] ^= 0x01
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bytes(pga)))


class TestPgaDecodeAndEncode:
    def test_roundtrip_rgba(self) -> None:
        pixels = bytes([
            255, 0, 0, 255,    0, 255, 0, 128,
            0, 0, 255, 64,     255, 255, 0, 0,
        ])
        src = DecodedImage(width=2, height=2, mode="RGBA", pixels=pixels)
        pga = _to_pga(encode_png(src))

        dec = get_native_image_decoder("PGA")
        assert dec is not None

        meta = dec.read_meta(BinaryReader(pga))
        assert meta.width == 2
        assert meta.height == 2
        assert meta.bpp == 32
        assert meta.format == "PGA"

        decoded = dec.decode(BinaryReader(pga))
        assert decoded.width == 2
        assert decoded.height == 2
        assert decoded.mode == "RGBA"
        assert decoded.pixels == pixels

        reencoded = encode_png(decoded)
        assert reencoded.startswith(_PNG_SIG)
        assert dec.decode(BinaryReader(_to_pga(reencoded))).pixels == pixels

    def test_decode_rgb_and_grayscale(self) -> None:
        dec = get_native_image_decoder("PGA")
        assert dec is not None

        rgb = DecodedImage(
            width=2, height=1, mode="RGB", pixels=bytes([12, 34, 56, 78, 90, 123])
        )
        decoded_rgb = dec.decode(BinaryReader(_to_pga(encode_png(rgb))))
        assert decoded_rgb.mode == "RGB"
        assert decoded_rgb.pixels == rgb.pixels

        gray = DecodedImage(width=3, height=1, mode="L", pixels=bytes([0, 128, 255]))
        pga_l = _to_pga(encode_png(gray))
        meta_l = dec.read_meta(BinaryReader(pga_l))
        assert meta_l.bpp == 8
        assert meta_l.format == "PGA"
        decoded_l = dec.decode(BinaryReader(pga_l))
        assert decoded_l.mode == "L"
        assert decoded_l.pixels == gray.pixels

    def test_decode_indexed_palette_with_trns(self) -> None:
        dec = get_native_image_decoder("PGA")
        assert dec is not None
        plte = bytes([255, 0, 0, 0, 0, 255])  # 0=red, 1=blue
        trns = bytes([100])  # index 0 alpha=100, index 1 alpha=255
        raw = bytes([0, 0, 1])  # filter=None, pixels=[0, 1]
        pga = _build_pga_raw(
            2, 1, 8, 3, raw, extra_chunks=_chunk(b"PLTE", plte) + _chunk(b"tRNS", trns)
        )
        decoded = dec.decode(BinaryReader(pga))
        assert decoded.mode == "RGBA"
        assert decoded.pixels == bytes([255, 0, 0, 100, 0, 0, 255, 255])
