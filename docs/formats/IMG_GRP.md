# IMG_GRP — Amaterasu Bitmap Format

- **Tag**: `GRP`
- **Extensions**: `.grp`
- **Category**: Image (uncompressed bottom-up BGRA32 bitmap)
- **Reference**: [`ImageGRP.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Amaterasu/ImageGRP.cs)

## Overview

`GRP` is an uncompressed 32-bit BGRA bitmap format used by the Amaterasu
translation of Muv-Luv. It stores a 12-byte little-endian header containing the
magic signature, signed canvas offsets, and unsigned 16-bit dimensions,
immediately followed by raw bottom-up BGRA32 scanlines.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"GRP\0"` (`0x00505247` LE) |
| `0x04` | 2 | `int16` | `offset_x` | Horizontal placement offset |
| `0x06` | 2 | `int16` | `offset_y` | Vertical placement offset |
| `0x08` | 2 | `uint16` | `width` | Image width in pixels |
| `0x0A` | 2 | `uint16` | `height` | Image height in pixels |
| `0x0C` | `width * height * 4` | bytes | `pixels` | Uncompressed `BGRA32` pixel rows stored **bottom-up** |

## Validation Rules

1. Total stream length must be at least `0x0C` (12) bytes.
2. `signature` at offset `0x00` must equal `b"GRP\x00"` (`0x00505247` LE).
3. `width` and `height` must be positive and within `MAX_IMAGE_DIM` and `MAX_IMAGE_PIXELS`.
4. At least `width * height * 4` bytes of pixel data must remain starting at offset `0x0C`.

## Decoding

1. Validate the 12-byte header and extract `offset_x`, `offset_y`, `width`, and `height` with `bpp = 32`.
2. Seek to offset `0x0C` and read `stride * height` bytes (`stride = width * 4`).
3. Flip scanlines from bottom-up order to top-down order.
4. Convert pixels from `BGRA32` to `RGBA32`, preserving the alpha channel.
5. Return a top-down `DecodedImage` in mode `"RGBA"` with the header `offset_x` and `offset_y`.

## Notes

- The reference implementation also supports writing (`GrpFormat.Write`) by emitting the 12-byte header followed by top-to-bottom flipped `BGRA32` rows.
- No compression or palette is used in this format.
