"""Integration tests for the pure-Python Ikura VRS/DO image decoder."""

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
from garex.backends.native.images.ikura_vrs import IkuraVrsDoImageDecoder
from garex.errors import CorruptArchiveError


def _make_palette(entries_rgb: dict[int, tuple[int, int, int]]) -> bytes:
    """Build a 0x300-byte palette in on-disk (B, R, G) order."""
    pal = bytearray(0x300)
    for idx, (r, g, b) in entries_rgb.items():
        base = idx * 3
        pal[base] = b
        pal[base + 1] = r
        pal[base + 2] = g
    return bytes(pal)


def _make_vrs_do(
    width: int,
    height: int,
    payload: bytes,
    *,
    signature: bytes = b"DO\x00\x00",
    reserved: bytes = b"\x00\x00\x00\x00",
    palette: bytes | None = None,
) -> bytes:
    if palette is None:
        palette = bytes(0x300)
    return signature + struct.pack("<HH", width, height) + reserved + palette + payload


def test_registry_and_metadata() -> None:
    decoder = get_native_image_decoder("VRS/DO")
    assert decoder is not None
    assert isinstance(decoder, IkuraVrsDoImageDecoder)
    assert decoder.tag == "VRS/DO"
    assert decoder.extensions == ("vrs",)
    assert decoder.aliases == ()


def test_probe_rejects_invalid_inputs() -> None:
    decoder = IkuraVrsDoImageDecoder()
    assert not decoder.probe(BinaryReader(b""))
    assert not decoder.probe(BinaryReader(b"DO\x00\x00\x02\x00\x02"))  # < 8 bytes
    assert not decoder.probe(BinaryReader(_make_vrs_do(2, 2, b"", signature=b"NOPE")))
    assert not decoder.probe(BinaryReader(_make_vrs_do(0, 2, b"")))
    assert not decoder.probe(BinaryReader(_make_vrs_do(2, 0, b"")))


def test_invalid_signature_raises() -> None:
    decoder = IkuraVrsDoImageDecoder()
    bad_sig = _make_vrs_do(2, 2, b"", signature=b"XX\x00\x00")
    with pytest.raises(CorruptArchiveError, match="signature"):
        decoder.read_meta(BinaryReader(bad_sig))


def test_truncated_header_raises() -> None:
    decoder = IkuraVrsDoImageDecoder()
    with pytest.raises(CorruptArchiveError, match="truncated header"):
        decoder.read_meta(BinaryReader(b"DO\x00\x00\x02\x00"))


@pytest.mark.parametrize(
    ("width", "height"),
    [
        (0, 1),
        (1, 0),
        (0, 0),
        (MAX_IMAGE_DIM + 1, 1),
        (1, MAX_IMAGE_DIM + 1),
        (10_000, 10_000),
    ],
)
def test_invalid_dimensions_raise(width: int, height: int) -> None:
    decoder = IkuraVrsDoImageDecoder()
    data = _make_vrs_do(width, height, b"")
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(data))


def test_truncated_palette_raises() -> None:
    decoder = IkuraVrsDoImageDecoder()
    header = b"DO\x00\x00" + struct.pack("<HH", 2, 2) + b"\x00\x00\x00\x00"
    with pytest.raises(CorruptArchiveError, match="palette"):
        decoder.decode(BinaryReader(header + b"\x00" * 0x100))


def test_truncated_header_before_palette_raises() -> None:
    decoder = IkuraVrsDoImageDecoder()
    # 8-byte header passes read_meta, but < 12 bytes before palette offset
    short = b"DO\x00\x00" + struct.pack("<HH", 2, 2) + b"\x00\x00"
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(short))


def test_truncated_compressed_stream_raises() -> None:
    decoder = IkuraVrsDoImageDecoder()
    # Literal run of 4 bytes, only 2 provided
    blob = _make_vrs_do(2, 2, bytes([0x04, 0x01, 0x02]))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(blob))


def test_rle_at_start_raises() -> None:
    decoder = IkuraVrsDoImageDecoder()
    # RLE op (0x41 -> count=2) at dst=0 reads dst-1 (-1)
    blob = _make_vrs_do(2, 2, bytes([0x41]))
    with pytest.raises(CorruptArchiveError, match="offset|RLE|underflow|start"):
        decoder.decode(BinaryReader(blob))


def test_backref_out_of_bounds_raises() -> None:
    decoder = IkuraVrsDoImageDecoder()
    # 1 literal byte (index 1), then backref offset = 5 > dst(1)
    blob = _make_vrs_do(4, 1, bytes([0x01, 0x01, 0x90, 0x04]))
    with pytest.raises(CorruptArchiveError, match="offset|back"):
        decoder.decode(BinaryReader(blob))


def test_output_overflow_raises() -> None:
    decoder = IkuraVrsDoImageDecoder()
    # Image is 2x1 (2 pixels), literal run requests 3 bytes
    blob = _make_vrs_do(2, 1, bytes([0x03, 0x01, 0x02, 0x03]))
    with pytest.raises(CorruptArchiveError, match="overflow|exceed"):
        decoder.decode(BinaryReader(blob))


def test_decode_synthetic_all_opcodes_and_encode_png() -> None:
    decoder = IkuraVrsDoImageDecoder()
    # Palette entries with distinct R, G, B to verify (B, R, G) -> (R, G, B) mapping
    palette_map = {
        1: (255, 10, 20),
        2: (30, 200, 40),
        3: (50, 60, 240),
        4: (250, 220, 15),
    }
    palette = _make_palette(palette_map)

    # Target 12-pixel image (4x3):
    # [1, 2, 2, 2, 2, 1, 2, 2, 1, 2, 2, 1]
    # Encode with all three opcode families:
    # 1) Literal (ctl=0x02 -> count=2): [1, 2]           -> dst=2
    # 2) RLE     (ctl=0x42 -> count=2+1=3): repeat 2 x3  -> dst=5
    # 3) Backref (ctl=0x80|0x10=0x90, lo=0x04 -> offset=5, count=1+2=3): copy [1,2,2] -> dst=8
    # 4) Overlapped backref (ctl=0x80|0x20=0xA0, lo=0x02 -> offset=3, count=2+2=4):
    #    from dst=8, src=5: dst[8]=dst[5]=1, dst[9]=dst[6]=2, dst[10]=dst[7]=2, dst[11]=dst[8]=1
    payload = bytes(
        [
            0x02, 1, 2,
            0x42,
            0x90, 0x04,
            0xA0, 0x02,
        ]
    )
    expected_indices = [1, 2, 2, 2, 2, 1, 2, 2, 1, 2, 2, 1]
    expected_rgb = b"".join(bytes(palette_map[i]) for i in expected_indices)

    blob = _make_vrs_do(4, 3, payload, palette=palette)
    reader = BinaryReader(blob)

    assert decoder.probe(reader) is True

    meta = decoder.read_meta(reader)
    assert meta.width == 4
    assert meta.height == 3
    assert meta.bpp == 8
    assert meta.format == "VRS/DO"

    img = decoder.decode(reader)
    assert img.width == 4
    assert img.height == 3
    assert img.mode == "RGB"
    assert img.pixels == expected_rgb

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type = struct.unpack(">I4s", png[8:16])
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    w, h, bit_depth, color_type = struct.unpack(">IIBB", png[16:26])
    assert (w, h, bit_depth, color_type) == (4, 3, 8, 2)

    idat_len, idat_type = struct.unpack(">I4s", png[33:41])
    assert idat_type == b"IDAT"
    scanlines = zlib.decompress(png[41 : 41 + idat_len])
    row_stride = 4 * 3
    expected_scanlines = b"".join(
        b"\x00" + expected_rgb[y * row_stride : (y + 1) * row_stride]
        for y in range(3)
    )
    assert scanlines == expected_scanlines


def test_decode_extended_counts() -> None:
    decoder = IkuraVrsDoImageDecoder()
    palette_map = {
        i: (i, (i * 2) & 0xFF, (i * 3) & 0xFF)
        for i in range(256)
    }
    palette = _make_palette(palette_map)

    # Extended literal: ctl=0x00, ext=2 -> count = 2 + 0x40 = 66
    literals = bytes([(i % 250) + 1 for i in range(66)])
    # Extended RLE: ctl=0x40, ext=1 -> count = (1 + 0x40) + 1 = 66
    # Extended backref: ctl=0x80, lo=0x00 (offset=1), ext=2 -> count = (2 + 8) + 2 = 12
    # Total = 66 + 66 + 12 = 144 = 12 * 12
    payload = bytes([0x00, 2]) + literals + bytes([0x40, 1, 0x80, 0x00, 2])

    expected_indices = list(literals) + [literals[-1]] * 66 + [literals[-1]] * 12
    expected_rgb = b"".join(bytes(palette_map[i]) for i in expected_indices)

    blob = _make_vrs_do(12, 12, payload, palette=palette)
    img = decoder.decode(BinaryReader(blob))
    assert img.width == 12
    assert img.height == 12
    assert img.mode == "RGB"
    assert img.pixels == expected_rgb
