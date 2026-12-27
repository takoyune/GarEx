# BPIC — Softpal Engine Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `BPIC` |
| Engine | Softpal |
| Extensions | `.bpic` |
| Signature | `0x43495042` (`"BPIC"` ASCII, little-endian uint32) |
| Bits per Pixel | 8 (Gray8), 24 (RGB24), or 32 (RGBA32) |
| Row Order | Top-down |
| Compression | None |
| Reference | [ImageBPIC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Softpal/ImageBPIC.cs) |

## File Layout

All multi-byte integers are little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"BPIC"` (`0x43495042`). |
| `0x04` | 4 | `uint32` | Image width in pixels. |
| `0x08` | 4 | `uint32` | Image height in pixels. |
| `0x0C` | 4 | `int32` | Bytes per pixel (`pixel_size`); must be `1`, `3`, or `4`. |
| `0x10` | `width * height * pixel_size` | `uint8[]` | Uncompressed top-down pixel data. |

## Channel Ordering

The stored pixel payload uses red-first ordering for multi-byte formats:

| `pixel_size` | `bpp` | Stored Order | Output Mode |
| --- | --- | --- | --- |
| `1` | `8` | Grayscale (`Y`) | `L` |
| `3` | `24` | `R, G, B` | `RGB` |
| `4` | `32` | `R, G, B, A` | `RGBA` |

In the reference handler, bytes 0 and 2 of each 3- or 4-byte pixel are swapped in order to produce WPF `Bgr24` / `Bgra32` buffers. When decoding directly to `RGB` / `RGBA`, no channel swap is required.

## Decoding Procedure

1. Verify the stream is at least 16 bytes long.
2. Read the magic signature at offset `0x00` and verify it equals `b"BPIC"`.
3. Read `width` (`uint32` LE) at offset `0x04`, `height` (`uint32` LE) at offset `0x08`, and `pixel_size` (`int32` LE) at offset `0x0C`.
4. Verify `pixel_size` is one of `1`, `3`, or `4`.
5. Validate `width` and `height` are positive and within safe decoder limits.
6. Seek to offset `0x10` and read exactly `width * height * pixel_size` bytes (fail on truncation).
7. Return the pixels directly with mode `L` (8 bpp), `RGB` (24 bpp), or `RGBA` (32 bpp).

## Validation Notes

- Streams shorter than 16 bytes, mismatched signatures, or unsupported `pixel_size` values raise `CorruptArchiveError`.
- Zero or excessively large dimensions are rejected before allocating the pixel buffer.
- Truncated pixel payloads raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
