# IMG_GSPIC — GsPack Image Format

- **Tag**: `GsPIC`
- **Extensions**: `.pic`
- **Category**: Image (LZSS-compressed raw raster)
- **Reference**: [`ImageGS.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/GsPack/ImageGS.cs)

## Overview

`GsPIC` is the raster image format used by the GsPack engine. It consists of a
little-endian header (`>= 0x20` bytes, optionally `>= 0x2C` bytes with alpha
flag and placement offsets) followed by an Okumura 1989 LZSS-compressed stream
containing an optional 256-entry `BGRX` palette (for 8-bpp images) and tightly
packed top-down scanlines.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | `uint32` | `signature` | `0x00040000` (`00 00 04 00`) |
| `0x04` | 4 | `uint32` | `packed_size` | Byte length of the LZSS-compressed payload |
| `0x08` | 4 | `uint32` | `unpacked_size` | Uncompressed payload size recorded in the header |
| `0x0C` | 4 | `uint32` | `header_size` | Byte offset to the start of the LZSS payload (`>= 0x20`) |
| `0x10` | 4 | `uint32` | `reserved` | Unused / skipped field |
| `0x14` | 4 | `uint32` | `width` | Image width in pixels |
| `0x18` | 4 | `uint32` | `height` | Image height in pixels |
| `0x1C` | 4 | `int32` | `bpp` | Bits per pixel (`8`, `16`, `24`, or `32`) |
| `0x20` | 4 | `int32` | `extra` | Optional (`header_size >= 0x2C`); non-zero enables alpha scan for 32-bpp images |
| `0x24` | 4 | `int32` | `offset_x` | Optional (`header_size >= 0x2C`); horizontal top-left offset |
| `0x28` | 4 | `int32` | `offset_y` | Optional (`header_size >= 0x2C`); vertical top-left offset |
| `header_size` | `packed_size` | bytes | `payload` | Okumura 1989 LZSS stream (4096-byte ring buffer, initial pos `0xFEE`, zero-filled) |

## Validation Rules

1. Total stream length must be at least `0x20` (32) bytes.
2. `signature` at offset `0x00` must equal `0x00040000`.
3. `header_size` must be at least `0x20` and strictly less than the stream length.
4. `packed_size` must be greater than `0`, and `header_size + packed_size` must not exceed the stream length.
5. `width` and `height` must be positive and within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS`.
6. `bpp` must be one of `8`, `16`, `24`, or `32`.
7. If `unpacked_size` is non-zero, it must be at least the expected decoded size (`(1024 if bpp == 8 else 0) + width * (bpp // 8) * height`).
8. The decompressed LZSS stream must yield at least the full palette (if 8-bpp) and pixel buffer bytes.

## Decoding

1. Validate the header and seek to `header_size`.
2. Read `packed_size` bytes and decompress using Okumura 1989 LZSS (`frame_size=0x1000`, `frame_init_pos=0xFEE`, `frame_fill=0`).
3. Interpret the decompressed payload by `bpp` with row stride `width * (bpp // 8)` (top-down):
   - `8` bpp: first `1024` bytes are a 256-entry `BGRX` palette (4 bytes per entry; alpha byte ignored), followed by `width * height` palette indices converted to `RGB`.
   - `16` bpp: little-endian `BGR565` pixels converted to `RGB`.
   - `24` bpp: `BGR24` pixels converted to `RGB`.
   - `32` bpp: `BGRA32`/`BGRX32` pixels converted to `RGBA`. Alpha is preserved only when `extra != 0` and at least one pixel has a non-zero alpha byte; otherwise alpha is forced opaque (`0xFF`).
4. Populate `offset_x` and `offset_y` from the extended header when `header_size >= 0x2C`, defaulting to `0` otherwise.

## Notes

- Encoding (`PicFormat.Write`) is not implemented in the reference format handler.
