# TIL — FC01 / AGSI Tiled Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `TIL` |
| Engine | FC01 (AGSI) |
| Extensions | `.til` |
| Signature | `0x304C4954` (`"TIL0"` ASCII, little-endian uint32) |
| Bits per Pixel | 32 (BGRA8888, uncompressed) |
| Row Order | Top-down, organized in rectangular tiles |
| Compression | Sparse per-scanline span encoding (zero-filled background) |
| Reference | [ImageTIL.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/FC01/ImageTIL.cs) |

## File Layout

All multi-byte integers are little-endian.

### Header (`0x14` bytes)

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"TIL0"` (`0x304C4954`). |
| `0x04` | 4 | `uint32` | Image width in pixels. |
| `0x08` | 4 | `uint32` | Image height in pixels. |
| `0x0C` | 4 | `int32` | Tile width in pixels. |
| `0x10` | 4 | `int32` | Tile height in pixels. |

### Tile Scanline Records (starting at `0x14`)

The image is partitioned into `tile_w = floor(width / tile_width)` columns and
`tile_h = floor(height / tile_height)` rows of tiles in row-major order. Each
tile contains `tile_height` consecutive scanline records in top-down order.

Each scanline record begins at `tile_position`:

| Relative Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `uint32` | `line_length`: total byte length of this record (used to advance `tile_position`). |
| `0x04` | 4 | `int32` | `has_data`: if `0`, the scanline is empty (remains transparent black). |
| `0x08` | 4 | `int32` | *(Present only when `has_data != 0`)* Horizontal pixel offset within the tile row. |
| `0x0C` | 4 | `int32` | *(Present only when `has_data != 0`)* Number of BGRA32 pixels in this span. |
| `0x10` | `length * 4` | `uint8[]` | *(Present only when `has_data != 0`)* Uncompressed BGRA32 pixel data. |

## Decoding Procedure

1. Verify the stream is at least `0x14` (20) bytes long and begins with `b"TIL0"`.
2. Read `width`, `height`, `tile_width`, and `tile_height`.
3. Validate `width` and `height` are positive and within safe decoder limits, and that `0 < tile_width <= width` and `0 < tile_height <= height`.
4. Allocate a zero-initialized BGRA32 pixel buffer of size `width * height * 4` bytes.
5. Set `tile_position = 0x14`, `stride = width * 4`, and iterate over `tile_h` tile rows, `tile_w` tile columns, and `tile_height` rows per tile:
   - Seek to `tile_position` and read `line_length` (`uint32`) and `has_data` (`int32`).
   - If `has_data != 0`, read `offset_px` (`int32`) and `length_px` (`int32`), validate bounds, and copy `length_px * 4` bytes into the destination row at byte offset `dst + offset_px * 4`.
   - Advance `tile_position += line_length` and `dst += stride`.
6. Convert the completed BGRA32 buffer to RGBA32 preserving alpha.

## Validation Notes

- Truncated headers, mismatched magic signatures, invalid image dimensions, or invalid tile dimensions (`<= 0` or larger than the image) raise `CorruptArchiveError`.
- Scanline records with `line_length < 8` (or `< 16` when `has_data != 0`), records extending past the end of the stream, negative span offsets/lengths, spans overflowing the tile width, or pixel payloads exceeding `line_length` raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
