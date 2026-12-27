"""Unit tests for shared bounded Okumura 1989 LZSS decompressor."""

from __future__ import annotations

import pytest

from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError


def _encode_literals(payload: bytes) -> bytes:
    """Encode raw bytes as literal-only LZSS stream (flag bits = 1)."""
    out = bytearray()
    for i in range(0, len(payload), 8):
        chunk = payload[i : i + 8]
        out.append((1 << len(chunk)) - 1)
        out.extend(chunk)
    return bytes(out)


def test_lzss_literals_and_eof_mode() -> None:
    sample = b"Hello, GarEx LZSS helper!"
    packed = _encode_literals(sample)
    assert decompress_lzss(packed, len(sample)) == sample
    assert decompress_lzss(packed, None) == sample


def test_lzss_backref_with_custom_frame_fill() -> None:
    # Back-reference to offset 0x000, count 3+2=5 bytes -> filled with 0x20 (' ')
    stream = bytes([0x00, 0x00, 0x02])
    assert decompress_lzss(stream, 5, frame_fill=0x20) == b"     "


def test_lzss_rejects_overflow_and_invalid_params() -> None:
    # Single backref repeating 18 bytes at a time
    bomb = bytes([0x00, 0x00, 0x0F]) * 8
    with pytest.raises(CorruptArchiveError, match="exceeds"):
        decompress_lzss(bomb, None, max_size=32)

    with pytest.raises(CorruptArchiveError, match="max_size"):
        decompress_lzss(b"", max_size=0)

    with pytest.raises(CorruptArchiveError, match="frame_size"):
        decompress_lzss(b"", frame_size=100)

    with pytest.raises(CorruptArchiveError, match="exceeds"):
        decompress_lzss(b"", uncompressed_size=64, max_size=32)
