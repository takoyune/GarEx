# B5 — CsWare Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `B5` |
| Engine | CsWare |
| Extensions | `.b5` |
| Signature | `0x00773562` (`b"b5w\x00"`, little-endian uint32) |
| Bits per Pixel | 16 (BGR555) |
| Row Order | Top-down |
| Compression | 16-bit literal / 2D backreference token stream |
| Reference | [ImageB5.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/CsWare/ImageB5.cs) |

## File Layout

All multi-byte integers are unsigned little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"b5w\x00"` (`0x00773562`). In the reference metadata reader, `SwapRgb` is set to `header[2] != 'w'`. |
| `0x04` | 2 | `uint16` | Image width in pixels. |
| `0x06` | 2 | `uint16` | Image height in pixels. |
| `0x08` | variable | `uint16[]` | Token stream encoding `width * height` BGR555 pixels row by row. |

## Offset Table

Before decoding pixels, a 128-entry signed pixel-offset table is constructed:

1. Indices `0..7`: `-1, -2, -3, -4, -5, -6, -7, -8` (same row, to the left).
2. Indices `8..127`: for `y = 1..8` (`offset = -y * width`), for `x = 6` down to `-8`: `offset + x` (up to 8 rows above).

## Token Stream Decoding

Each row decodes `w = width` pixels using little-endian 16-bit tokens `v`:

- **Literal (`v & 0x8000 != 0`)**:
  - If `SwapRgb` is true: `v = (((v | 0xFFE0) << 10) | ((v >> 10) & 0x1F) | (v & 0x3E0)) & 0xFFFF`.
  - Otherwise: `v = v & 0x7FFF`.
  - Emit `v` as one BGR555 pixel and decrement `w` by 1.
- **Backreference (`v & 0x8000 == 0`)**:
  - `count = v & 0xFF`.
  - `delta = offsets[v >> 8]`.
  - Copy `count` pixels sequentially from `dst + delta` to `dst` (overlapping copies are allowed when `delta < 0`).
  - Decrement `w` by `count`.

The decoded BGR555 buffer is expanded to top-down RGB24 using `bgr555_to_rgb`.

## Validation Notes

- Headers shorter than 8 bytes or with a mismatched magic signature raise `CorruptArchiveError`.
- Zero or excessive dimensions are rejected via `validate_image_dimensions`.
- Backreference tokens with `count == 0`, `count > remaining_row_width`, or an out-of-range/forward source index (`src < 0` or `src >= dst`) raise `CorruptArchiveError`.
- Truncated token streams raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
