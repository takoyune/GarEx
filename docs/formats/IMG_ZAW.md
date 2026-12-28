# IMG_ZAW — GEM/vnengine Image Format

- **Tag**: `ZAW`
- **Extensions**: `.zaw`
- **Category**: Image (zlib-compressed raw pixels)
- **Reference**: [`ImageZAW.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/VnEngine/ImageZAW.cs)

## Overview

`ZAW` is a simple zlib-compressed raster image format used by GEM/vnengine.
A fixed `0x40`-byte CRC-protected header stores the pixel format code,
dimensions, and display offsets, followed directly by a zlib-compressed pixel buffer.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | `0x0057415A` LE (`b"ZAW\x00"`) |
| `0x04` | 4 | `uint32` | `crc32` | IEEE CRC-32 of the `0x40`-byte header with bytes `0x04..0x07` zeroed |
| `0x08` | 4 | bytes | `reserved` | Unused by the decoder |
| `0x0C` | 1 | `uint8` | `format` | `3` = 32 bpp RGBA, `2` = 16 bpp Gray+Alpha, `1` = 24 bpp RGB, other = 8 bpp Gray |
| `0x0D` | 3 | bytes | `reserved` | Unused by the decoder |
| `0x10` | 4 | `uint32` | `width` | Image width in pixels |
| `0x14` | 4 | `uint32` | `height` | Image height in pixels |
| `0x18` | 4 | `int32` | `offset_x` | Horizontal placement offset |
| `0x1C` | 4 | `int32` | `offset_y` | Vertical placement offset |
| `0x20` | `0x20` | bytes | `reserved` | Covered by `crc32`, unused by the decoder |
| `0x40` | variable | bytes | `payload` | Zlib-compressed top-down pixel buffer |

## Validation Rules

1. Total stream length must be at least `0x40` (64) bytes.
2. `signature` at offset `0x00` must equal `b"ZAW\x00"`.
3. `crc32` at offset `0x04` must match the IEEE CRC-32 computed over the full `0x40`-byte header with bytes `0x04..0x07` set to zero.
4. `width` and `height` must be positive and within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS`.
5. A non-empty zlib payload must follow offset `0x40`, and its decompressed size must match `width * height * (bpp // 8)` without exceeding that bound.

## Decoding

1. Validate the `0x40`-byte header and extract `bpp`, `width`, `height`, `offset_x`, and `offset_y`.
2. Decompress the payload starting at offset `0x40` using bounded zlib decompression (`safe_zlib_decompress`).
3. Convert pixels to a top-down `DecodedImage`:
   - `8` bpp (`format` not in `{1, 2, 3}`): output mode `"L"`, raw bytes unchanged.
   - `24` bpp (`format == 1`): output mode `"RGB"`, raw bytes unchanged.
   - `16` bpp (`format == 2`): each `(gray, raw_alpha)` pair expands to `"RGBA"` with `R = G = B = gray` and `A = min(raw_alpha * 0xFF // 0x80, 0xFF)`.
   - `32` bpp (`format == 3`): input pixels are `RGBA` with half-range alpha (`0x00..0x80`); output mode `"RGBA"` with `A = min(raw_alpha * 0xFF // 0x80, 0xFF)`.

## Notes

- Writing (`ZawFormat.Write`) is not implemented in the reference decoder.
- Alpha values in `16`-bpp and `32`-bpp images are scaled from `[0x00, 0x80]` to `[0x00, 0xFF]` and clamped at `0xFF`.
