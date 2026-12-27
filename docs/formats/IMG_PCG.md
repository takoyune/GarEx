# IMG_PCG — Software House Parsley Image Format

- **Tag**: `PCG`
- **Extensions**: `.pcg`
- **Category**: Image (uncompressed 32-bit BGRA)
- **Reference**: [`ImagePCG.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Software%20House%20Parsley/ImagePCG.cs)

## Overview

`PCG` is a simple uncompressed raster image format used by Software House Parsley titles.
A 20-byte (`0x14`) header containing the `PCG0` magic signature and image dimensions is
immediately followed by raw top-down 32-bit BGRA pixel data.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"PCG0"` (`0x30474350` LE) |
| `0x04` | 8 | bytes | `reserved` | Unknown / reserved header bytes (ignored) |
| `0x0C` | 4 | `uint32` | `width` | Image width in pixels |
| `0x10` | 4 | `uint32` | `height` | Image height in pixels |
| `0x14` | `width * height * 4` | bytes | `pixels` | Raw 32-bit BGRA (`B, G, R, A`), row-major top-down |

## Validation Rules

1. Total stream length must be at least `0x14` (20) bytes.
2. `signature` at offset `0x00` must equal `b"PCG0"`.
3. `width` and `height` must be positive and within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS` limits.
4. For seekable streams with known length, total stream length must equal `width * height * 4 + 0x14` exactly (no truncation and no trailing data).

## Decoding

1. Validate the header and dimensions as described above.
2. Seek to offset `0x14` and read `width * height * 4` bytes of BGRA32 pixel data.
3. Convert channel order from BGRA32 to RGBA32 (`mode="RGBA"`, preserving the alpha channel).
4. Emit a top-down `DecodedImage`.

## Notes

- Encoding / writing (`PcgFormat.Write`) is not implemented in the reference decoder.
- No palette, compression, or coordinate offset fields are present in the format.
