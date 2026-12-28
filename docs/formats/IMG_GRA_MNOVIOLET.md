# IMG_GRA_MNOVIOLET — M no Violet Image Format

- **Tag**: `GRA`
- **Extensions**: `.gra`, `.mas`
- **Category**: Image (Okumura LZSS-compressed bottom-up raster)
- **Reference**: [`ImageGRA.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/MnoViolet/ImageGRA.cs)

## Overview

`GRA` is the image format used by the *M no Violet* visual novel engine. It stores
an Okumura 1989 LZSS-compressed, bottom-up, DWORD-aligned raster bitmap in 8-bit
grayscale, 24-bit BGR, or 32-bit BGRA pixel format.

## Binary Layout

### Standard Header (`0x14` bytes)

Used when `sign` is `0x00617267` (`'gra'`, 24-bit BGR) or `0x0073616D` (`'mas'`, 8-bit grayscale).

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | `uint32` LE | `sign` | `0x00617267` (`gra\0`) or `0x0073616D` (`mas\0`) |
| `0x04` | 4 | `uint32` LE | `width` | Image width in pixels |
| `0x08` | 4 | `uint32` LE | `height` | Image height in pixels |
| `0x0C` | 4 | `int32` LE | `packed_size` | Compressed LZSS payload length in bytes |
| `0x10` | 4 | `int32` LE | `unpacked_size` | Decompressed raster size in bytes |
| `0x14` | `packed_size` | bytes | `payload` | Okumura 1989 LZSS-compressed pixel data |

### Extended Header (`0x18` bytes)

Used when `sign` is `1`.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | `uint32` LE | `sign` | `1` |
| `0x04` | 4 | `uint32` LE | `width` | Image width in pixels |
| `0x08` | 4 | `uint32` LE | `height` | Image height in pixels |
| `0x0C` | 4 | `int32` LE | `bpp` | Bits per pixel (`8`, `24`, or `32`) |
| `0x10` | 4 | `int32` LE | `packed_size` | Compressed LZSS payload length in bytes |
| `0x14` | 4 | `int32` LE | `unpacked_size` | Decompressed raster size in bytes |
| `0x18` | `packed_size` | bytes | `payload` | Okumura 1989 LZSS-compressed pixel data |

## Decompression & Pixel Conversion

1. Read `packed_size` bytes starting at `data_offset` (`0x14` or `0x18`).
2. Decompress using Okumura 1989 LZSS (`frame_size=0x1000`, `frame_init_pos=0xFEE`,
   `frame_fill=0x00`) with a target output length of `unpacked_size` and strict upper
   size bounds.
3. Compute the DWORD-aligned row stride:
   `stride = ((width * bpp // 8) + 3) & ~3`.
4. Flip rows from bottom-up to top-down order while stripping any per-row padding bytes
   between `width * (bpp // 8)` and `stride`.
5. Convert channels to standard top-down modes:
   - **8 bpp**: Grayscale (`L`)
   - **24 bpp**: BGR24 → `RGB`
   - **32 bpp**: BGRA32 → `RGBA`
