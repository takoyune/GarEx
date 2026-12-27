# IMG_HBM — Rit's Image Format

- **Tag**: `HBM`
- **Extensions**: `.hbm`
- **Category**: Image (16-bit BGR555, optionally zlib-compressed and vertically flipped)
- **Reference**: [`ImageHBM.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Rits/ImageHBM.cs)

## Overview

`HBM` is the bitmap image format used by the Rits engine. It stores raw 16-bit
`BGR555` scanlines padded to 4-byte row boundaries. Depending on flag bits in
the header, the pixel payload may be zlib-compressed and/or stored bottom-up.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | `0x004D4248` LE (ASCII `"HBM\0"`) |
| `0x04` | 4 | `uint32` | `width` | Image width in pixels |
| `0x08` | 4 | `uint32` | `height` | Image height in pixels |
| `0x0C` | 1 | `uint8` | `flags` | Bit `0x10`: zlib-compressed; bit `0x20`: bottom-up (flipped) |
| `0x0D` | 3 | bytes | `reserved` | Unused header bytes |
| `0x10` | 4 | bytes | `comp_extra` | Present only when `flags & 0x10` is set (skipped before zlib stream) |
| `0x10` / `0x14` | variable | bytes | `pixels` | Raw or zlib-compressed 16-bit `BGR555` scanlines |

## Validation Rules

1. Total stream length must be at least `0x10` (16) bytes.
2. `signature` at offset `0x00` must equal `b"HBM\x00"` (`0x004D4248` LE).
3. `width` and `height` must be positive and within `MAX_IMAGE_DIM` and `MAX_IMAGE_PIXELS`.
4. Row stride is computed as `stride = (2 * width + 3) & ~3`, and total expected buffer size is `expected_len = stride * height`.
5. When `flags & 0x10` is set:
   - Stream length must exceed `0x14` (20) bytes.
   - The zlib stream starting at offset `0x14` must decompress cleanly within `expected_len` bytes via bounded decompression (`safe_zlib_decompress`).
   - Decompressed length must be at least `expected_len` bytes.
6. When `flags & 0x10` is clear:
   - At least `expected_len` bytes must remain starting at offset `0x10`.

## Decoding

1. Parse and validate the 16-byte header (`width`, `height`, `is_compressed`, `is_flipped`).
2. Read the `stride * height` pixel buffer:
   - If compressed: seek to `0x14`, read the remaining stream, and decompress with `safe_zlib_decompress(..., max_size=expected_len)`.
   - If uncompressed: seek to `0x10` and read `expected_len` bytes.
3. Extract `height` tightly packed rows of `width * 2` bytes (stripping any 2-byte padding when `width` is odd). If `is_flipped` is set, read rows in reverse order so the output is top-down.
4. Convert little-endian `BGR555` pixels to `RGB24` using `bgr555_to_rgb` and return `DecodedImage(width=width, height=height, mode="RGB", pixels=rgb)`.

## Notes

- Bit depth is fixed at 16 bpp (`BGR555`); the format has no alpha channel or palette.
- Writing (`HbmFormat.Write`) is not implemented in the reference implementation.
- No coordinate offset fields are present in the header.
