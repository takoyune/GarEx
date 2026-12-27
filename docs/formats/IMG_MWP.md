# MWP — Emic Engine Bitmap Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `MWP` |
| Engine | Emic |
| Extensions | `.mwp`, `.bmp` |
| Signatures | `0x1050574D` (`b"MWP\x10"`), `0x4C594554` (`b"TEYL"`) |
| Bits per Pixel | 32 (BGRA8888, uncompressed) |
| Row Order | Top-down |
| Compression | None |
| Reference | [ImageMWP.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Emic/ImageMWP.cs) |

## File Layout

All multi-byte integers are unsigned 32-bit little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"MWP\x10"` (`0x1050574D`) or `b"TEYL"` (`0x4C594554`). |
| `0x04` | 4 | `uint32` | Image width in pixels. |
| `0x08` | 4 | `uint32` | Image height in pixels. |
| `0x0C` | `width * height * 4` | `uint8[]` | Uncompressed top-down BGRA32 pixel data. |

## Decoding Procedure

1. Verify the stream is at least 12 bytes long.
2. Read the 4-byte signature at offset `0x00` and verify it matches `b"MWP\x10"` or `b"TEYL"`.
3. Read `width` at offset `0x04` and `height` at offset `0x08`; validate both are positive and within safe decoder limits.
4. Seek to offset `0x0C` and read exactly `width * height * 4` bytes (fail on truncation).
5. Swizzle each 4-byte pixel from `B, G, R, A` to `R, G, B, A` preserving alpha.

## Validation Notes

- Streams with an unrecognized signature are rejected.
- Zero or excessively large dimensions are rejected before allocating the pixel buffer.
- Truncated headers or pixel payloads raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
- The `.bmp` extension is shared with standard Windows BMP files; probing relies on the 4-byte `MWP\x10` / `TEYL` signature.
