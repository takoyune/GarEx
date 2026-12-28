# IMG_SUR — TamaSoft ADV System Image Format

- **Tag**: `SUR`
- **Extensions**: `.sur`
- **Category**: Image (LZSS-compressed BGRA32)
- **Reference**: [`ImageSUR.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/TamaSoft/ImageSUR.cs)

## Overview

`SUR` is a raster image format used by the TamaSoft ADV system. It stores a
32-bit `BGRA` top-down pixel buffer compressed with a custom-offset LZSS stream
behind a 32-byte (`0x20`) header.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"ESUR"` (`0x52555345` LE) |
| `0x04` | 4 | bytes | `reserved` | Unused by the reference decoder |
| `0x08` | 4 | `uint32` | `width` | Image width in pixels |
| `0x0C` | 4 | `uint32` | `height` | Image height in pixels |
| `0x10` | 16 | bytes | `header_pad` | Remaining header bytes before pixel payload |
| `0x20` | variable | bytes | `payload` | Custom LZSS-compressed `BGRA32` pixel data |

## Validation Rules

1. Stream must contain at least `0x10` bytes to read metadata, and at least `0x20` bytes to decode pixel data.
2. `signature` at offset `0x00` must equal `b"ESUR"`.
3. `width` and `height` must be positive and satisfy `MAX_IMAGE_DIM` and `MAX_IMAGE_PIXELS` guards.
4. Decompression must not run past the end of the input payload before `width * height * 4` bytes are produced.

## Compression (Custom LZSS)

The payload at offset `0x20` uses a 4096-byte (`0x1000`) zero-initialized ring
buffer (`frame`) with initial write cursor `frame_pos = 0xFEE` and mask `0xFFF`.
Control bytes are consumed LSB-first (8 operations per control byte):

- **Flag bit `1` (literal)**: read 1 byte `b`, write `b` to both `frame[frame_pos]` and output, advance `frame_pos = (frame_pos + 1) & 0xFFF`.
- **Flag bit `0` (back-reference)**: read 2 bytes `lo`, `hi`:
  - `offset = (lo << 4) | (hi >> 4)` (12-bit ring-buffer index; differs from standard LZSS byte/nibble packing)
  - `count = min(3 + (hi & 0x0F), remaining_output)`
  - Copy `count` bytes from `frame[offset]`, advancing both `offset` and `frame_pos` modulo `0x1000`, and emitting each byte to the output buffer.

## Pixel Format

- Uncompressed output length is `width * height * 4` bytes.
- Layout is top-down row-major `BGRA32`, converted directly to `RGBA` for `DecodedImage`.
- No coordinate offset fields are present in the format.
