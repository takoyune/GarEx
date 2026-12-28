# CP3 — Seraphim Engine Multi-Frame Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `CP3` |
| Engine | Seraphim |
| Extensions | `.cp3` |
| Signature | `0x58335043` (`"CP3X"` ASCII, little-endian uint32) |
| Header Size | `0x3C` (60 bytes) |
| Bits per Pixel | 32 (BGRA32, uncompressed) |
| Row Order | Bottom-up (flipped on decode) |
| Compression | None |
| Reference | [ImageCP3.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Seraphim/ImageCP3.cs) |

## File Layout

All multi-byte integers are unsigned 32-bit little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"CP3X"` (`0x58335043`). |
| `0x04` | `0x30` | `uint8[48]` | Reserved / unknown header bytes (not parsed by the reference decoder). |
| `0x34` | 4 | `uint32` | Image width in pixels. |
| `0x38` | 4 | `uint32` | Image height in pixels. |
| `0x3C` | `width * height * 4` | `uint8[]` | Uncompressed bottom-up BGRA32 pixel data. |

## Decoding Procedure

1. Verify the stream is at least `0x3C` (60) bytes long.
2. Read the `0x3C`-byte header and verify offset `0x00..0x04` equals `b"CP3X"`.
3. Read `width` (uint32 LE) at offset `0x34` and `height` (uint32 LE) at offset `0x38`.
4. Validate `width` and `height` are positive and within safe decoder limits.
5. Seek to offset `0x3C` and read `stride * height` bytes where `stride = width * 4` (fail on truncation).
6. Flip row order from bottom-up to top-down.
7. Swizzle each 4-byte pixel from `B, G, R, A` to `R, G, B, A` preserving alpha.

## Validation Notes

- Files shorter than `0x3C` bytes or with a mismatched magic signature are rejected.
- Zero or excessively large dimensions are rejected before allocating the pixel buffer.
- Truncated pixel payloads raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
