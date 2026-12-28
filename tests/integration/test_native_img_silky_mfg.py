"""Integration tests for the native Silky MFG image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.silky_mfg import SilkyMfgDecoder
from garex.errors import CorruptArchiveError


def _build_mfg(
    width: int,
    height: int,
    pixel_rows: bytes,
    *,
    signature: bytes = b"MFG_",
    stride: int | None = None,
    data_size: int | None = None,
    skip_tables: list[int] | None = None,
) -> bytes:
    """Build a synthetic Silky MFG image buffer."""
    actual_stride = (len(pixel_rows) // height) if (stride is None and height > 0) else (stride or 0)
    actual_data_size = actual_stride * height if data_size is None else data_size
    header = struct.pack("<4sIIII", signature, actual_data_size, width, height, actual_stride)
    table = bytearray()
    if signature != b"MFG_" and skip_tables is not None:
        for count in skip_tables:
            table.extend(struct.pack("<I", count))
            table.extend(b"\xaa" * (count * 8))
    return header + bytes(table) + pixel_rows


def test_registry_and_probe() -> None:
    dec = get_native_image_decoder("MFG")
    assert isinstance(dec, SilkyMfgDecoder)
    assert dec.tag == "MFG"
    assert dec.aliases == ()
    assert ".mfp" in dec.extensions

    for sig in (b"MFG_", b"MFGA", b"MFGC"):
        sample = _build_mfg(
            1, 1, b"\x11\x22\x33", signature=sig, stride=3, skip_tables=[0] if sig != b"MFG_" else None
        )
        assert dec.probe(BinaryReader(sample))
        assert isinstance(probe_native_image(BinaryReader(sample)), SilkyMfgDecoder)

    assert not dec.probe(BinaryReader(b"MFGX" + b"\x00" * 16))
    assert not dec.probe(BinaryReader(b"NOPE" + b"\x00" * 16))
    assert not dec.probe(BinaryReader(b"MFG_"))


def test_invalid_signature_and_corrupt_headers() -> None:
    dec = SilkyMfgDecoder()

    # Invalid signature
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(b"BAD!" + b"\x00" * 16))

    # Truncated header
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(b"MFG_" + b"\x00" * 10))

    # Zero dimensions
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<4sIIII", b"MFG_", 0, 0, 2, 0)))

    # Excessive dimensions (> MAX_IMAGE_DIM)
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<4sIIII", b"MFG_", 0, 20000, 1, 60000)))

    # stride < width
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<4sIIII", b"MFG_", 4, 4, 2, 2)))

    # data_size != stride * height
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<4sIIII", b"MFG_", 99, 2, 2, 6)))

    # Unsupported BPP (e.g. 8bpp / stride == width)
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(struct.pack("<4sIIII", b"MFG_", 4, 2, 2, 2)))

    # Truncated pixel buffer
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(_build_mfg(2, 1, b"\x01\x02\x03", stride=6, data_size=6)))

    # Out-of-bounds skip table count in MFGA
    bad_skip = struct.pack("<4sIIII", b"MFGA", 3, 1, 1, 3) + struct.pack("<I", 100)
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(bad_skip))

    # Truncated skip table header in MFGC
    short_skip = struct.pack("<4sIIII", b"MFGC", 6, 1, 2, 3) + struct.pack("<I", 0)
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(short_skip))


def test_decode_mfg_plain_24bpp_and_encode_png() -> None:
    # 2x2 BGR24 top-down
    rows = bytes([
        0, 0, 255,   0, 255, 0,   # Row 0: red, green
        255, 0, 0,   30, 20, 10,  # Row 1: blue, (10,20,30)
    ])
    mfg = _build_mfg(2, 2, rows, signature=b"MFG_", stride=6)
    dec = SilkyMfgDecoder()

    meta = dec.read_meta(BinaryReader(mfg))
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 24, "MFG")

    img = dec.decode(BinaryReader(mfg))
    assert (img.width, img.height, img.mode) == (2, 2, "RGB")
    assert img.pixels == bytes([
        255, 0, 0,   0, 255, 0,
        0, 0, 255,   10, 20, 30,
    ])

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png and b"IEND" in png


def test_decode_mfg_plain_32bpp_and_encode_png() -> None:
    # 2x1 BGRA32 top-down
    rows = bytes([50, 100, 200, 128, 30, 20, 10, 255])
    mfg = _build_mfg(2, 1, rows, signature=b"MFG_", stride=8)
    dec = SilkyMfgDecoder()

    meta = dec.read_meta(BinaryReader(mfg))
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 1, 32, "MFG")

    img = dec.decode(BinaryReader(mfg))
    assert (img.width, img.height, img.mode) == (2, 1, "RGBA")
    assert img.pixels == bytes([200, 100, 50, 128, 10, 20, 30, 255])

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png and b"IEND" in png


@pytest.mark.parametrize("sig", [b"MFGA", b"MFGC"])
def test_decode_mfg_with_skip_tables(sig: bytes) -> None:
    # 2x2 BGR24 with per-row skip tables of varying lengths
    rows = bytes([
        1, 2, 3,   4, 5, 6,
        7, 8, 9,   10, 11, 12,
    ])
    mfg = _build_mfg(2, 2, rows, signature=sig, stride=6, skip_tables=[2, 1])
    dec = SilkyMfgDecoder()

    meta = dec.read_meta(BinaryReader(mfg))
    assert (meta.width, meta.height, meta.bpp, meta.format) == (2, 2, 24, "MFG")

    img = dec.decode(BinaryReader(mfg))
    assert (img.width, img.height, img.mode) == (2, 2, "RGB")
    assert img.pixels == bytes([
        3, 2, 1,   6, 5, 4,
        9, 8, 7,   12, 11, 10,
    ])
