"""Shared Okumura 1989 LZSS decompression helper (Pure Python, bounded).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/LzssStream.cs
"""

from __future__ import annotations

from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE
from garex.errors import CorruptArchiveError


def decompress_lzss(
    data: bytes,
    uncompressed_size: int | None = None,
    *,
    frame_size: int = 0x1000,
    frame_init_pos: int = 0xFEE,
    frame_fill: int = 0,
    max_size: int = DEFAULT_MAX_DECOMPRESS_SIZE,
) -> bytes:
    """Decompress an Okumura 1989 LZSS stream with strict output bounds.

    Args:
        data: Raw LZSS-compressed bytes.
        uncompressed_size: Exact expected output size, or None to decompress until EOF.
        frame_size: Sliding-window ring buffer size (must be a positive power of two).
        frame_init_pos: Initial write position inside the ring buffer.
        frame_fill: Initial byte value filling the ring buffer (0x00 or 0x20 typically).
        max_size: Hard upper bound on output bytes to prevent decompression bombs.

    Raises:
        CorruptArchiveError: On invalid parameters or output exceeding ``max_size``.
    """
    if max_size <= 0:
        raise CorruptArchiveError(f"Invalid max_size {max_size} for LZSS decompression")
    if frame_size <= 0 or (frame_size & (frame_size - 1)) != 0:
        raise CorruptArchiveError(f"Invalid LZSS frame_size {frame_size}; must be power of two")
    if uncompressed_size is not None and (uncompressed_size < 0 or uncompressed_size > max_size):
        raise CorruptArchiveError(
            f"LZSS uncompressed_size {uncompressed_size} exceeds allowed limit ({max_size} bytes)"
        )

    limit = uncompressed_size if uncompressed_size is not None else max_size
    frame = bytearray([frame_fill & 0xFF]) * frame_size
    frame_mask = frame_size - 1
    frame_pos = frame_init_pos & frame_mask

    out = bytearray()
    in_pos = 0
    in_len = len(data)

    while in_pos < in_len and len(out) < limit:
        ctl = data[in_pos]
        in_pos += 1

        bit = 1
        while bit < 0x100 and in_pos < in_len and len(out) < limit:
            if ctl & bit:
                b = data[in_pos]
                in_pos += 1
                frame[frame_pos] = b
                frame_pos = (frame_pos + 1) & frame_mask
                out.append(b)
            else:
                if in_pos + 1 >= in_len:
                    break
                lo = data[in_pos]
                hi = data[in_pos + 1]
                in_pos += 2
                offset = ((hi & 0xF0) << 4) | lo
                count = 3 + (hi & 0x0F)
                for _ in range(count):
                    if len(out) >= limit:
                        if uncompressed_size is None:
                            raise CorruptArchiveError(
                                f"Decompressed LZSS payload exceeds maximum allowed size ({max_size} bytes)"
                            )
                        break
                    v = frame[offset]
                    offset = (offset + 1) & frame_mask
                    frame[frame_pos] = v
                    frame_pos = (frame_pos + 1) & frame_mask
                    out.append(v)
            bit <<= 1

    if uncompressed_size is None and in_pos < in_len and len(out) >= max_size:
        raise CorruptArchiveError(
            f"Decompressed LZSS payload exceeds maximum allowed size ({max_size} bytes)"
        )

    return bytes(out)
