# IMG_NGP — NAGS Engine Image Format

- **Tag**: `NGP`
- **Extensions**: `.ngp`
- **Category**: Image (zlib-compressed raw pixels)
- **Reference**: [`ImageNGP.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Nags/ImageNGP.cs)

## Overview

`NGP` is the image format used by the NA Game System (NAGS) engine. It stores
a fixed 260-byte (`0x104`) header containing dimensions, color depth, compressed
size, and uncompressed size, followed immediately by a zlib-compressed raw
top-down pixel buffer.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"NGP "` (`0x2050474E` LE) |
| `0x04` | 14 | bytes | `reserved_0` | Unused by the decoder |
| `0x12` | 4 | `int32` | `packed_size` | Byte length of zlib-compressed payload at `0x104` |
| `0x16` | 4 | `uint32` | `width` | Image width in pixels |
| `0x1A` | 4 | `uint32` | `height` | Image height in pixels |
| `0x1E` | 2 | `uint16` | `bytes_per_pixel` | Bytes per pixel (`1`, `3`, or `4`); `bpp = bytes_per_pixel * 8` |
| `0x20` | 224 | bytes | `reserved_1` | Unused by the decoder |
| `0x100` | 4 | `int32` | `unpacked_size` | Expected byte length of the decompressed pixel buffer |
| `0x104` | `packed_size` | bytes | `payload` | Zlib-compressed raw top-down pixel data |

## Validation Rules

1. Total stream length must be at least `0x104` (260) bytes.
2. `signature` at offset `0x00` must equal `b"NGP "`.
3. `packed_size` and `unpacked_size` must both be strictly positive (`> 0`).
4. `unpacked_size` must not exceed `DEFAULT_MAX_DECOMPRESS_SIZE`.
5. `width` and `height` must be positive and within `MAX_IMAGE_DIM` and `MAX_IMAGE_PIXELS`.
6. `bytes_per_pixel * 8` (`bpp`) must be one of the supported color depths: `8`, `24`, or `32`.
7. `0x104 + packed_size` must not exceed the stream length.
8. `unpacked_size` must be at least `width * height * bytes_per_pixel`.
9. The zlib payload must decompress cleanly without exceeding `unpacked_size`, and the decompressed length must equal `unpacked_size`.

## Decoding

1. Parse and validate the `0x104`-byte header fields.
2. Read `packed_size` bytes starting at offset `0x104`.
3. Decompress the payload with bounded zlib decompression (`safe_zlib_decompress(compressed, max_size=unpacked_size)`).
4. Verify `len(raw) == unpacked_size` and slice to `width * height * bytes_per_pixel` bytes.
5. Convert raw pixels to a top-down `DecodedImage`:
   - `32` bpp (`BGRA32`): convert to `RGBA` via `bgra_to_rgba`.
   - `24` bpp (`BGR24`): convert to `RGB` via `bgr_to_rgb`.
   - `8` bpp (`Gray8`): keep as `L` (grayscale).

## Notes

- No coordinate offset fields are present in the format (`offset_x = 0`, `offset_y = 0`).
- Writing is not implemented in the reference format handler.
