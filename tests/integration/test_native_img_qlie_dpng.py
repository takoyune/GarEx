"""Integration tests for the pure-Python QLIE DPNG image decoder."""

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
from garex.errors import CorruptArchiveError

_DPNG_SIG = b"DPNG"
_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _build_dpng(
    width: int,
    height: int,
    tiles: list[tuple[int, int, int, int, bytes]],
    *,
    sig: bytes = _DPNG_SIG,
    reserved: bytes = b"\x00\x00\x00\x00",
    tile_count_override: int | None = None,
) -> bytes:
    """Build a synthetic DPNG stream from (x, y, tw, th, png_bytes) tuples."""
    count = len(tiles) if tile_count_override is None else tile_count_override
    out = bytearray()
    out += sig
    out += reserved
    out += struct.pack("<iII", count, width, height)
    for x, y, tw, th, payload in tiles:
        out += struct.pack("<iiiiI", x, y, tw, th, len(payload))
        out += b"\x00" * 8
        out += payload
    return bytes(out)


class TestQlieDpngRegistration:
    def test_registered_and_discoverable(self) -> None:
        dec = get_native_image_decoder("DPNG")
        assert dec is not None
        assert dec.tag == "DPNG"
        assert dec.kind == "image"
        assert dec.extensions == ("png",)
        assert dec.aliases == ()

    def test_case_insensitive_lookup(self) -> None:
        assert get_native_image_decoder("dpng") is get_native_image_decoder("DPNG")


class TestQlieDpngProbeAndValidation:
    def test_probe_accepts_valid_dpng(self) -> None:
        tile_png = encode_png(
            DecodedImage(width=1, height=1, mode="RGBA", pixels=b"\xff\x00\x00\xff")
        )
        data = _build_dpng(1, 1, [(0, 0, 1, 1, tile_png)])
        dec = get_native_image_decoder("DPNG")
        assert dec is not None
        assert dec.probe(BinaryReader(data)) is True
        assert probe_native_image(BinaryReader(data)) is dec

    def test_probe_rejects_standard_png_short_or_bad_tile_count(self) -> None:
        dec = get_native_image_decoder("DPNG")
        assert dec is not None
        png = encode_png(DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x01\x02\x03"))
        assert dec.probe(BinaryReader(png)) is False
        assert dec.probe(BinaryReader(b"DPNG")) is False
        assert dec.probe(BinaryReader(b"BAD!")) is False
        zero_tiles = _build_dpng(2, 2, [], tile_count_override=0)
        assert dec.probe(BinaryReader(zero_tiles)) is False

    def test_invalid_signature_raises(self) -> None:
        dec = get_native_image_decoder("DPNG")
        assert dec is not None
        bad_sig = _build_dpng(2, 2, [], sig=b"XXXX", tile_count_override=1)
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_sig))
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(bad_sig))
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(b"DPNG\x00\x00\x00\x00"))

    def test_corrupt_bounds_and_dims_raise(self) -> None:
        dec = get_native_image_decoder("DPNG")
        assert dec is not None

        # Zero / negative tile count
        for bad_count in (0, -1):
            raw = _build_dpng(4, 4, [], tile_count_override=bad_count)
            with pytest.raises(CorruptArchiveError):
                dec.read_meta(BinaryReader(raw))

        # Tile count exceeding stream size
        too_many_tiles = _build_dpng(4, 4, [], tile_count_override=100)
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(too_many_tiles))

        # Zero width / height
        zero_w = _build_dpng(0, 4, [(0, 0, 0, 0, b"")])
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(zero_w))

        zero_h = _build_dpng(4, 0, [(0, 0, 0, 0, b"")])
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(zero_h))

        # Excessive dimensions
        huge = _build_dpng(32768, 2, [(0, 0, 0, 0, b"")])
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(huge))

        # Truncated tile payload
        valid_tile = encode_png(
            DecodedImage(width=1, height=1, mode="RGBA", pixels=b"\x10\x20\x30\xff")
        )
        truncated = bytearray(_build_dpng(1, 1, [(0, 0, 1, 1, valid_tile)]))
        truncated = truncated[:-5]
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(bytes(truncated)))

        # Out-of-bounds tile placement
        oob_right = _build_dpng(2, 2, [(2, 0, 1, 1, valid_tile)])
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(oob_right))

        oob_neg = _build_dpng(2, 2, [(-1, 0, 1, 1, valid_tile)])
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(oob_neg))

        # Invalid embedded PNG signature
        bad_png = _build_dpng(1, 1, [(0, 0, 1, 1, b"NOT_A_PNG_DATA_AT_ALL")])
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(bad_png))


class TestQlieDpngDecodeAndEncode:
    def test_read_meta_decode_and_encode_png_tiled_rgba(self) -> None:
        # 4x2 canvas with two 2x2 tiles placed side by side
        left_px = bytes([
            255, 0, 0, 255,   0, 255, 0, 128,
            0, 0, 255, 64,    255, 255, 0, 255,
        ])
        right_px = bytes([
            10, 20, 30, 255,  40, 50, 60, 200,
            70, 80, 90, 100,  110, 120, 130, 0,
        ])
        left_png = encode_png(DecodedImage(width=2, height=2, mode="RGBA", pixels=left_px))
        right_png = encode_png(DecodedImage(width=2, height=2, mode="RGBA", pixels=right_px))

        dpng = _build_dpng(
            4,
            2,
            [
                (0, 0, 2, 2, left_png),
                (2, 0, 2, 2, right_png),
            ],
        )

        dec = get_native_image_decoder("DPNG")
        assert dec is not None

        meta = dec.read_meta(BinaryReader(dpng))
        assert meta.width == 4
        assert meta.height == 2
        assert meta.bpp == 32
        assert meta.format == "DPNG"

        decoded = dec.decode(BinaryReader(dpng))
        assert decoded.width == 4
        assert decoded.height == 2
        assert decoded.mode == "RGBA"

        expected = (
            left_px[0:8] + right_px[0:8]
            + left_px[8:16] + right_px[8:16]
        )
        assert decoded.pixels == expected

        encoded = encode_png(decoded)
        assert encoded.startswith(_PNG_SIG)
        assert len(encoded) > 0

    def test_empty_tile_skipped_leaves_transparent_and_rgb_l_tiles_convert(self) -> None:
        rgb_tile = encode_png(DecodedImage(width=1, height=1, mode="RGB", pixels=b"\x11\x22\x33"))
        gray_tile = encode_png(DecodedImage(width=1, height=1, mode="L", pixels=b"\x80"))

        dpng = _build_dpng(
            3,
            1,
            [
                (0, 0, 1, 1, rgb_tile),
                (1, 0, 1, 1, b""),  # empty tile skipped -> stays (0,0,0,0)
                (2, 0, 1, 1, gray_tile),
            ],
        )

        dec = get_native_image_decoder("DPNG")
        assert dec is not None
        decoded = dec.decode(BinaryReader(dpng))
        assert decoded.width == 3
        assert decoded.height == 1
        assert decoded.mode == "RGBA"
        assert decoded.pixels == bytes([
            0x11, 0x22, 0x33, 0xFF,
            0x00, 0x00, 0x00, 0x00,
            0x80, 0x80, 0x80, 0xFF,
        ])
