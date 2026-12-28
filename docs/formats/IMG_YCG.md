# IMG_YCG — YU-RIS Compressed Image Format

- **Tag**: `YCG`
- **Extensions**: `.ycg`
- **Category**: Image (dual zlib-compressed BGRA32)
- **Reference**: [`ImageYCG.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/YuRis/ImageYCG.cs)

## Overview

`YCG` is a YU-RIS compressed image container holding a 32-bit BGRA bitmap split
across two sequential compressed payloads. A fixed 56-byte (`0x38`) header
records dimensions, bit depth, compression method, and the unpacked/compressed
sizes of both chunks.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | `"YCG\x00"` (`0x00474359` LE) |
| `0x04` | 4 | `uint32` | `width` | Image width in pixels |
| `0x08` | 4 | `uint32` | `height` | Image height in pixels |
| `0x0C` | 4 | `int32` | `bpp` | Bits per pixel (typically `32`) |
| `0x10` | 4 | `int32` | `compression_method` | `1` = zlib (supported); `2` = YSSnp (unsupported) |
| `0x14` | 12 | bytes | `reserved_1` | Unused / unknown header fields |
| `0x20` | 4 | `int32` | `unpacked_size_1` | Uncompressed byte length of chunk 1 |
| `0x24` | 4 | `int32` | `compressed_size_1` | Compressed byte length of chunk 1 |
| `0x28` | 8 | bytes | `reserved_2` | Unused / unknown header fields |
| `0x30` | 4 | `int32` | `unpacked_size_2` | Uncompressed byte length of chunk 2 |
| `0x34` | 4 | `int32` | `compressed_size_2` | Compressed byte length of chunk 2 |
| `0x38` | `compressed_size_1` | bytes | `payload_1` | First zlib stream |
| `0x38 + compressed_size_1` | `compressed_size_2` | bytes | `payload_2` | Second zlib stream |

## Validation Rules

1. Total stream length must be at least `0x38` (56) bytes.
2. `signature` at offset `0x00` must equal `b"YCG\x00"`.
3. `width` and `height` must be positive and within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS`.
4. `bpp` must be positive.
5. `unpacked_size_1` and `unpacked_size_2` must be non-negative; `compressed_size_1` and `compressed_size_2` must be strictly positive.
6. `compression_method` must be `1` (zlib). Method `2` (`YSSnp`) and all other values raise `CorruptArchiveError`.
7. `unpacked_size_1 + unpacked_size_2` must equal `width * height * 4` (BGRA32 buffer size).
8. `0x38 + compressed_size_1 + compressed_size_2` must not exceed the stream length.
9. Each zlib stream must decompress cleanly within its declared unpacked size, and its decompressed byte count must exactly match `unpacked_size_1` / `unpacked_size_2`.

## Decoding

1. Parse and validate the `0x38`-byte header.
2. Decompress chunk 1 from offset `0x38` (`compressed_size_1` bytes) into `unpacked_size_1` bytes using bounded zlib decompression (`safe_zlib_decompress`).
3. Decompress chunk 2 from offset `0x38 + compressed_size_1` (`compressed_size_2` bytes) into `unpacked_size_2` bytes using bounded zlib decompression.
4. Concatenate the two decompressed chunks to form the top-down BGRA32 pixel buffer (`width * height * 4` bytes).
5. Convert BGRA32 to RGBA32 and return a top-down `DecodedImage` with `mode="RGBA"`.

## Notes

- Method `2` (`YSSnp` compression) is not implemented in either the reference implementation or GarEx.
- Encoding (`YcgFormat.Write`) is not implemented in the reference implementation.
- No coordinate offset fields are present in the format.
