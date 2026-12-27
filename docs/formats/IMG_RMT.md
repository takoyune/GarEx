# IMG_RMT — Ai5 Engine Compressed Image Format

- **Tag**: `RMT`
- **Extensions**: `.rmt`
- **Category**: Image (LZSS-compressed delta-encoded BGRA32)
- **Reference**: [`ImageRMT.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/elf/ImageRMT.cs)

## Overview

`RMT` is a 32-bit BGRA image format used by elf's Ai5 engine. A 20-byte header
carries the `"RMT "` magic signature, signed canvas offsets, and image
dimensions, immediately followed by an Okumura LZSS-compressed pixel buffer
that uses horizontal-then-vertical byte-delta prediction and bottom-up row
storage.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"RMT "` (`0x20544D52` LE) |
| `0x04` | 4 | `int32` | `offset_x` | Horizontal placement offset |
| `0x08` | 4 | `int32` | `offset_y` | Vertical placement offset |
| `0x0C` | 4 | `uint32` | `width` | Image width in pixels |
| `0x10` | 4 | `uint32` | `height` | Image height in pixels |
| `0x14` | variable | bytes | `payload` | LZSS-compressed delta-encoded BGRA32 pixels (bottom-up) |

Bit depth is always **32 bpp** (`BGRA32`).

## Validation Rules

1. Total stream length must be at least `0x14` (20) bytes.
2. `signature` at offset `0x00` must equal `b"RMT "`.
3. `width` and `height` must pass `validate_image_dimensions` (positive, within `MAX_IMAGE_DIM` and `MAX_IMAGE_PIXELS`).
4. `stride * height` (where `stride = width * 4`) must not exceed `DEFAULT_MAX_DECOMPRESS_SIZE`.
5. The compressed payload starting at `0x14` must be non-empty and decompress via bounded Okumura LZSS to the exact expected length `width * height * 4` bytes.

## Decoding

1. Parse and validate the 20-byte header (`offset_x`, `offset_y`, `width`, `height`).
2. Decompress the payload starting at offset `0x14` using Okumura 1989 LZSS with default parameters (`frame_size = 0x1000`, `frame_init_pos = 0xFEE`, `frame_fill = 0x00`) to `expected_size = width * height * 4` bytes.
3. Reconstruct delta-encoded bytes modulo 256:
   - **First row**: for `i = 4, 8, ..., stride - 4`, add the previous pixel's 4 bytes (`pixels[i + c] = (pixels[i + c] + pixels[i - 4 + c]) & 0xFF`).
   - **Remaining rows**: for `i = stride, stride + 4, ..., len(pixels) - 4`, add the pixel directly above in buffer order (`pixels[i + c] = (pixels[i + c] + pixels[i - stride + c]) & 0xFF`).
4. Flip rows from bottom-up to top-down order.
5. Convert `BGRA32` to `RGBA32` and return a `DecodedImage` with `mode="RGBA"` and preserved `offset_x`, `offset_y`.

## Notes

- Writing (`RmtFormat.Write` in the reference implementation) is not implemented.
- The alpha channel is preserved verbatim from the decoded `BGRA32` buffer.
