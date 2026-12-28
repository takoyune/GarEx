# IMG_CWD — Crowd Hi-Color Bitmap Format (`CWD`)

- **Tag**: `CWD`
- **Extensions**: `.cwd`
- **Category**: Image (uncompressed 15-bit BGR555 bitmap)
- **Reference**: [`ImageCWL.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Crowd/ImageCWL.cs)

## Overview

`CWD` is Crowd's uncompressed hi-color bitmap format. It consists of a fixed
56-byte (`0x38`) header with a 28-byte ASCII signature, key-obfuscated width
and height fields, and raw top-down little-endian `BGR555` pixel data.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 28 | bytes | `signature` | ASCII `"cwd format  - version 1.00 -"` (two spaces before `-`) |
| `0x1C` | 16 | bytes | `reserved` | Unused by decoder |
| `0x2C` | 4 | uint32 | `encoded_width` | `(width - key) mod 2^32` |
| `0x30` | 4 | uint32 | `encoded_height` | `(height - key) mod 2^32` |
| `0x34` | 1 | uint8 | `key_byte` | Single-byte offset used to derive `key` |
| `0x35` | 3 | bytes | `reserved` | Unused by decoder |
| `0x38` | `width * height * 2` | bytes | `pixels` | Raw top-down little-endian `BGR555` pixels |

## Dimension Decoding

```text
key    = (header[0x34] + 0x259A) mod 2^32
width  = (uint32_le(header, 0x2C) + key) mod 2^32
height = (uint32_le(header, 0x30) + key) mod 2^32
```

## Validation Rules

1. Stream length must be at least `0x38` (56) bytes.
2. The first 28 bytes must equal `b"cwd format  - version 1.00 -"`.
3. Decoded `width` and `height` must be positive and within `MAX_IMAGE_DIM` and `MAX_IMAGE_PIXELS`.
4. At least `width * height * 2` bytes of pixel data must follow the header at offset `0x38`.

## Decoding

1. Read and validate the `0x38`-byte header and compute `width` and `height` with 32-bit unsigned wraparound.
2. Read `width * height * 2` bytes starting at offset `0x38`.
3. Convert little-endian `BGR555` pixels (15 bpp) to 24-bit `RGB` (`DecodedImage` with `mode="RGB"`).

## Notes

- Encoding/writing is not implemented in the reference implementation (`CanWrite = false`).
- `ImageCWL.cs` also defines `CWL`, an `SZDD` LZSS-compressed container that wraps a `CWD` stream; `CWD` handles the uncompressed bitmap directly.
