"""Integration tests for the pure-Python FC01 TIL image decoder."""

from __future__ import annotations

import struct
import zlib

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    encode_png,
    get_native_image_decoder,
)
from garex.backends.native.images.fc01_til import Fc01TilImageDecoder
from garex.errors import CorruptArchiveError


def _make_header(
    width: int,
    height: int,
    tile_width: int,
    tile_height: int,
    *,
    signature: bytes = b"TIL0",
) -> bytes:
    return signature + struct.pack("<IIii", width, height, tile_width, tile_height)


def _empty_line(padding: bytes = b"") -> bytes:
    line_length = 8 + len(padding)
    return struct.pack("<Ii", line_length, 0) + padding


def _data_line(offset_px: int, pixels_bgra: bytes, *, padding: bytes = b"") -> bytes:
    length_px = len(pixels_bgra) // 4
    line_length = 16 + len(pixels_bgra) + len(padding)
    return (
        struct.pack("<Iiii", line_length, 1, offset_px, length_px)
        + pixels_bgra
        + padding
    )


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("TIL")
    assert decoder is not None
    assert isinstance(decoder, Fc01TilImageDecoder)
    assert decoder.tag == "TIL"
    assert decoder.extensions == ("til",)
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = Fc01TilImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"TIL0\x02\x00\x00\x00"))  # < 20 bytes
    assert not decoder.probe(BinaryReader(_make_header(2, 2, 2, 2, signature=b"NOPE")))
    assert decoder.probe(BinaryReader(_make_header(2, 2, 2, 2)))


def test_invalid_signature_and_truncated_header_raise() -> None:
    decoder = Fc01TilImageDecoder()
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(_make_header(2, 2, 2, 2, signature=b"BAD!")))
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"TIL0\x02\x00\x00\x00"))


@pytest.mark.parametrize(
    ("width", "height", "tile_w", "tile_h"),
    [
        (0, 2, 1, 1),
        (2, 0, 1, 1),
        (MAX_IMAGE_DIM + 1, 1, 1, 1),
        (10_000, 10_000, 10, 10),
        (4, 4, 0, 2),
        (4, 4, 2, 0),
        (4, 4, -2, 2),
        (4, 4, 2, -2),
        (4, 4, 5, 2),
        (4, 4, 2, 5),
    ],
)
def test_invalid_dimensions_and_tile_sizes_raise(
    width: int, height: int, tile_w: int, tile_h: int
) -> None:
    decoder = Fc01TilImageDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(_make_header(width, height, tile_w, tile_h)))


def test_corrupt_scanline_bounds_raise() -> None:
    decoder = Fc01TilImageDecoder()
    header = _make_header(2, 1, 2, 1)

    # Truncated scanline record (no data after header)
    with pytest.raises(CorruptArchiveError, match="truncated scanline"):
        decoder.decode(BinaryReader(header))

    # line_length smaller than empty record header (8 bytes)
    bad_len = header + struct.pack("<Ii", 4, 0)
    with pytest.raises(CorruptArchiveError, match="invalid line_length"):
        decoder.decode(BinaryReader(bad_len))

    # line_length exceeds stream size
    overflow_len = header + struct.pack("<Ii", 64, 0)
    with pytest.raises(CorruptArchiveError, match="exceeds stream size"):
        decoder.decode(BinaryReader(overflow_len))

    # Non-zero flag with line_length < 16
    short_data_hdr = header + struct.pack("<Ii", 8, 1)
    with pytest.raises(CorruptArchiveError, match="truncated scanline header"):
        decoder.decode(BinaryReader(short_data_hdr))

    # Negative offset / length
    neg_offset = header + struct.pack("<Iiii", 16, 1, -1, 0)
    with pytest.raises(CorruptArchiveError, match="negative span"):
        decoder.decode(BinaryReader(neg_offset))

    # Span overflows tile width
    wide_span = header + struct.pack("<Iiii", 24, 1, 1, 2) + b"\x00" * 8
    with pytest.raises(CorruptArchiveError, match="exceeds tile width"):
        decoder.decode(BinaryReader(wide_span))

    # Pixel payload exceeds declared line_length
    short_payload = header + struct.pack("<Iiii", 16, 1, 0, 2) + b"\x00" * 8
    with pytest.raises(CorruptArchiveError, match="exceeds line_length"):
        decoder.decode(BinaryReader(short_payload))


def test_decode_synthetic_multitile_and_encode_png() -> None:
    """Decode a 4x2 image split into four 2x1 tiles with empty, offset, and padded rows."""
    decoder = Fc01TilImageDecoder()

    # Colors in BGRA:
    blue_bgra = bytes([255, 0, 0, 255])
    green_bgra = bytes([0, 255, 0, 128])
    red_bgra = bytes([0, 0, 255, 64])
    zero_rgba = bytes([0, 0, 0, 0])

    # Tile layout (tile_width=2, tile_height=1, image=4x2 => 2x2 tiles):
    # Tile (0,0) row 0: [blue, transparent]
    t00 = _data_line(0, blue_bgra, padding=b"\xaa\xbb")
    # Tile (1,0) row 0: empty -> [transparent, transparent]
    t10 = _empty_line(padding=b"\xcc")
    # Tile (0,1) row 1: offset=1 -> [transparent, green]
    t01 = _data_line(1, green_bgra)
    # Tile (1,1) row 1: full -> [red, blue]
    t11 = _data_line(0, red_bgra + blue_bgra)

    blob = _make_header(4, 2, 2, 1) + t00 + t10 + t01 + t11
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert meta.width == 4
    assert meta.height == 2
    assert meta.bpp == 32
    assert meta.format == "TIL"

    expected_rgba = (
        bytes([0, 0, 255, 255]) + zero_rgba + zero_rgba + zero_rgba
        + zero_rgba + bytes([0, 255, 0, 128]) + bytes([255, 0, 0, 64]) + bytes([0, 0, 255, 255])
    )

    img = decoder.decode(reader)
    assert img.width == 4
    assert img.height == 2
    assert img.mode == "RGBA"
    assert img.pixels == expected_rgba

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type = struct.unpack(">I4s", png[8:16])
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (4, 2, 8, 6)

    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    scanlines = zlib.decompress(png[41 : 41 + idat_len])
    assert scanlines == (
        b"\x00" + expected_rgba[:16] + b"\x00" + expected_rgba[16:]
    )
