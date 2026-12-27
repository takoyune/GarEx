"""Integration tests for the pure-Python PSM obfuscated PNG image decoder."""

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
_PSM_SIG = b"\xedPNG\r\n\x1a\n"


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _to_psm(png_bytes: bytes) -> bytes:
    assert png_bytes.startswith(_PNG_SIG)
    return b"\xed" + png_bytes[1:]


def _build_psm_raw(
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
    return _to_psm(png)


class TestPsmRegistration:
    def test_registered_and_discoverable(self) -> None:
        dec = get_native_image_decoder("PSM")
        assert dec is not None
        assert dec.tag == "PSM"
        assert dec.extensions == ("psm",)
        assert dec.aliases == ()

    def test_case_insensitive_lookup(self) -> None:
        assert get_native_image_decoder("psm") is get_native_image_decoder("PSM")


class TestPsmProbeAndValidation:
    def test_probe_accepts_valid_psm(self) -> None:
        img = DecodedImage(width=2, height=1, mode="RGB", pixels=b"\xff\x00\x00\x00\xff\x00")
        psm = _to_psm(encode_png(img))
        dec = get_native_image_decoder("PSM")
        assert dec is not None
        assert dec.probe(BinaryReader(psm)) is True
        assert probe_native_image(BinaryReader(psm)) is dec

    def test_probe_rejects_standard_png_and_garbage(self) -> None:
        dec = get_native_image_decoder("PSM")
        assert dec is not None
        img = DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x01\x02\x03")
        assert dec.probe(BinaryReader(encode_png(img))) is False
        assert dec.probe(BinaryReader(b"NOTAPSM!")) is False
        assert dec.probe(BinaryReader(b"\xedPNG")) is False

    def test_invalid_signature_raises(self) -> None:
        dec = get_native_image_decoder("PSM")
        assert dec is not None
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(b"\x89PNG\r\n\x1a\n" + b"\x00" * 30))
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(b"BAD!"))

    def test_corrupt_ihdr_dimensions_raises(self) -> None:
        dec = get_native_image_decoder("PSM")
        assert dec is not None
        # Zero width
        bad_zero = _PSM_SIG + _chunk(
            b"IHDR", struct.pack(">IIBBBBB", 0, 10, 8, 6, 0, 0, 0)
        )
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_zero))

        # Excessive dimensions
        bad_huge = _PSM_SIG + _chunk(
            b"IHDR", struct.pack(">IIBBBBB", 32768, 1, 8, 6, 0, 0, 0)
        )
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_huge))

    def test_corrupt_chunk_crc_and_bounds_raises(self) -> None:
        dec = get_native_image_decoder("PSM")
        assert dec is not None
        img = DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x10\x20\x30")
        psm = bytearray(_to_psm(encode_png(img)))
        # Flip last byte of IHDR CRC
        psm[32] ^= 0xFF
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bytes(psm)))

        # Truncated chunk length exceeding file size
        truncated = _PSM_SIG + struct.pack(">I", 9999) + b"IHDR" + b"\x00" * 17
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(truncated))

    def test_missing_iend_and_idat_raises(self) -> None:
        dec = get_native_image_decoder("PSM")
        assert dec is not None
        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
        no_iend = _PSM_SIG + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(b"\x00\x01\x02\x03"))
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(no_iend))

        no_idat = _PSM_SIG + _chunk(b"IHDR", ihdr) + _chunk(b"IEND", b"")
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(no_idat))


class TestPsmDecodeAndEncode:
    def test_roundtrip_rgba(self) -> None:
        pixels = bytes([
            255, 0, 0, 255,    0, 255, 0, 128,
            0, 0, 255, 64,     255, 255, 0, 0,
        ])
        src = DecodedImage(width=2, height=2, mode="RGBA", pixels=pixels)
        psm = _to_psm(encode_png(src))

        dec = get_native_image_decoder("PSM")
        assert dec is not None

        meta = dec.read_meta(BinaryReader(psm))
        assert meta.width == 2
        assert meta.height == 2
        assert meta.bpp == 32
        assert meta.format == "PSM"

        decoded = dec.decode(BinaryReader(psm))
        assert decoded.width == 2
        assert decoded.height == 2
        assert decoded.mode == "RGBA"
        assert decoded.pixels == pixels

        reencoded = encode_png(decoded)
        assert reencoded.startswith(_PNG_SIG)
        assert dec.decode(BinaryReader(_to_psm(reencoded))).pixels == pixels

    def test_decode_rgb_and_grayscale(self) -> None:
        dec = get_native_image_decoder("PSM")
        assert dec is not None

        rgb = DecodedImage(
            width=2, height=1, mode="RGB", pixels=bytes([12, 34, 56, 78, 90, 123])
        )
        decoded_rgb = dec.decode(BinaryReader(_to_psm(encode_png(rgb))))
        assert decoded_rgb.mode == "RGB"
        assert decoded_rgb.pixels == rgb.pixels

        gray = DecodedImage(width=3, height=1, mode="L", pixels=bytes([0, 128, 255]))
        meta_l = dec.read_meta(BinaryReader(_to_psm(encode_png(gray))))
        assert meta_l.bpp == 8
        decoded_l = dec.decode(BinaryReader(_to_psm(encode_png(gray))))
        assert decoded_l.mode == "L"
        assert decoded_l.pixels == gray.pixels

    def test_decode_indexed_palette_with_trns(self) -> None:
        dec = get_native_image_decoder("PSM")
        assert dec is not None
        plte = bytes([255, 0, 0, 0, 0, 255])  # 0=red, 1=blue
        trns = bytes([100])  # index 0 alpha=100, index 1 alpha=255
        raw = bytes([0, 0, 1])  # filter=None, pixels=[0, 1]
        psm = _build_psm_raw(
            2, 1, 8, 3, raw, extra_chunks=_chunk(b"PLTE", plte) + _chunk(b"tRNS", trns)
        )
        decoded = dec.decode(BinaryReader(psm))
        assert decoded.mode == "RGBA"
        assert decoded.pixels == bytes([255, 0, 0, 100, 0, 0, 255, 255])

    def test_decode_all_png_filters_sub_up_avg_paeth(self) -> None:
        dec = get_native_image_decoder("PSM")
        assert dec is not None
        # 2x4 RGB image; encode rows with filter types 1 (Sub), 2 (Up), 3 (Avg), 4 (Paeth)
        row0 = bytes([10, 20, 30, 50, 60, 70])
        row1 = bytes([15, 25, 35, 65, 75, 85])
        row2 = bytes([20, 30, 40, 80, 90, 100])
        row3 = bytes([25, 35, 45, 95, 105, 115])

        # Filter 1 (Sub) on row0
        f_row0 = bytes([1, 10, 20, 30, (50 - 10) & 0xFF, (60 - 20) & 0xFF, (70 - 30) & 0xFF])
        # Filter 2 (Up) on row1
        f_row1 = bytes([2] + [(row1[i] - row0[i]) & 0xFF for i in range(6)])
        # Filter 3 (Average) on row2
        f_row2 = bytes([3] + [
            (row2[i] - (((row2[i - 3] if i >= 3 else 0) + row1[i]) >> 1)) & 0xFF
            for i in range(6)
        ])
        # Filter 4 (Paeth) on row3
        def paeth(a: int, b: int, c: int) -> int:
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            return a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)

        f_row3 = bytes([4] + [
            (row3[i] - paeth(row3[i - 3] if i >= 3 else 0, row2[i], row2[i - 3] if i >= 3 else 0)) & 0xFF
            for i in range(6)
        ])

        psm = _build_psm_raw(2, 4, 8, 2, f_row0 + f_row1 + f_row2 + f_row3)
        decoded = dec.decode(BinaryReader(psm))
        assert decoded.mode == "RGB"
        assert decoded.pixels == row0 + row1 + row2 + row3

    def test_decode_adam7_interlaced_rgb(self) -> None:
        dec = get_native_image_decoder("PSM")
        assert dec is not None
        # 2x2 RGB image with Adam7 passes:
        # Pass 1 (x0=0,y0=0,dx=8,dy=8): (0,0)
        # Pass 6 (x0=1,y0=0,dx=2,dy=2): (1,0)
        # Pass 7 (x0=0,y0=1,dx=1,dy=2): (0,1), (1,1)
        raw = (
            bytes([0, 255, 0, 0])              # pass 1: (0,0) red
            + bytes([0, 0, 255, 0])            # pass 6: (1,0) green
            + bytes([0, 0, 0, 255, 255, 255, 0])  # pass 7: (0,1) blue, (1,1) yellow
        )
        psm = _build_psm_raw(2, 2, 8, 2, raw, interlace=1)
        decoded = dec.decode(BinaryReader(psm))
        assert decoded.mode == "RGB"
        assert decoded.pixels == bytes([
            255, 0, 0,     0, 255, 0,
            0, 0, 255,     255, 255, 0,
        ])
