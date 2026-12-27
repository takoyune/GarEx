# BGRA — G2 Engine Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `BGRA` |
| Engine | G2 |
| Extensions | `.argb`, `.arg` |
| Signature | `0x41524742` (`"BGRA"` ASCII, little-endian uint32) |
| Bits per Pixel | 32 (BGRA8888, uncompressed) |
| Row Order | Top-down |
| Compression | None |
| Reference | [ImageBGRA.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/G2/ImageBGRA.cs) |

## File Layout

All multi-byte integers are unsigned 32-bit little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"BGRA"` (`0x41524742`). |
| `0x04` | 4 | `uint32` | Channel bit-layout descriptor; must equal `0x08080808` (8 bits per channel for B, G, R, A). |
| `0x08` | 4 | `uint32` | Image width in pixels. |
| `0x0C` | 4 | `uint32` | Image height in pixels. |
| `0x10` | `width * height * 4` | `uint8[]` | Uncompressed top-down BGRA32 pixel data. |

## Decoding Procedure

1. Verify the stream is at least 16 bytes long.
2. Read the magic signature at offset `0x00` and verify it equals `b"BGRA"`.
3. Read the channel descriptor at offset `0x04` and verify it equals `0x08080808`.
4. Read `width` at offset `0x08` and `height` at offset `0x0C`; validate both are positive and within safe decoder limits.
5. Seek to offset `0x10` and read exactly `width * height * 4` bytes (fail on truncation).
6. Swizzle each 4-byte pixel from `B, G, R, A` to `R, G, B, A` preserving alpha.

## Validation Notes

- Files with a mismatched magic signature or a channel descriptor other than `0x08080808` are rejected.
- Zero or excessively large dimensions are rejected before allocating the pixel buffer.
- Truncated headers or pixel payloads raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
