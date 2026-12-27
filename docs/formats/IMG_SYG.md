# SYG — Risa Game Platform System Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `SYG` |
| Engine | Risa game platform (WestVision) |
| Extensions | `.syg` |
| Signature | `0x47595324` (`"$SYG"` ASCII, little-endian uint32) |
| Bits per Pixel | 24 (BGR24) or 32 (BGR24 + separate 8-bit alpha plane) |
| Row Order | Top-down |
| Compression | None |
| Reference | [ImageSYG.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Risa/ImageSYG.cs) |

## File Layout

All multi-byte integers are unsigned 32-bit little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"$SYG"` (`0x47595324`). |
| `0x04` | 12 | `uint8[12]` | Reserved / unknown header fields (ignored by the decoder). |
| `0x10` | 4 | `uint32` | Image width in pixels. |
| `0x14` | 4 | `uint32` | Image height in pixels. |
| `0x18` | 4 | `uint8[4]` | Reserved / unknown header field (ignored by the decoder). |
| `0x1C` | 4 | `uint32` | `alpha_offset` relative to offset `0x20`. `0` indicates no alpha plane (24-bit RGB). |
| `0x20` | `width * height * 3` | `uint8[]` | Uncompressed top-down BGR24 color pixel data. |
| `0x20 + alpha_offset` | `width * height` | `uint8[]` | Optional uncompressed top-down 8-bit alpha plane (present when `alpha_offset != 0`). |

## Decoding Procedure

1. Verify the stream is at least `0x20` (32) bytes long.
2. Read the magic signature at offset `0x00` and verify it equals `b"$SYG"`.
3. Read `width` (`0x10`), `height` (`0x14`), and `alpha_offset` (`0x1C`).
4. Validate `width` and `height` are positive and within safe decoder dimension and pixel-count limits.
5. Set `bpp` to `24` when `alpha_offset == 0`, otherwise `32`.
6. Seek to offset `0x20` and read exactly `width * height * 3` bytes of top-down BGR24 pixel data (fail on truncation).
7. If `alpha_offset == 0`:
   - Convert BGR24 to RGB24 and return an `RGB` image.
8. If `alpha_offset != 0`:
   - Seek to `0x20 + alpha_offset` and read exactly `width * height` bytes of 8-bit alpha data (fail on out-of-bounds offset or truncation).
   - Interleave each BGR24 pixel with its corresponding alpha byte into top-down RGBA32 (`R, G, B, A`) and return an `RGBA` image.

## Validation Notes

- Streams shorter than `0x20` bytes or with a mismatched magic signature are rejected.
- Zero, negative, or excessively large dimensions are rejected before allocating pixel buffers.
- Truncated color pixel data, out-of-bounds `alpha_offset`, or truncated alpha planes raise `CorruptArchiveError`.
- In the reference handler, a short read on the alpha plane silently falls back to BGR24; this decoder validates bounds strictly and raises `CorruptArchiveError` instead.
- Write support is not implemented in the reference format handler.
