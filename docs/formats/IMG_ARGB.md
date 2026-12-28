# ARGB — QLIE Image Format

## Overview

| Field | Value |
|---|---|
| **Tag** | `ARGB` |
| **Description** | QLIE image format |
| **Extensions** | *(none)* |
| **Kind** | Image |
| **Signature (LE u32)** | `0x42475241` (`41 52 47 42` / `"ARGB"`) |
| **Upstream Reference** | https://github.com/morkt/GARbro/blob/master/ArcFormats/Qlie/ImageARGB.cs |

## Format Description

ARGB (`ARGBSaveData1`) is a container image format used by the QLIE visual novel engine. It stores a 25-byte header followed immediately by an embedded JPEG color image and an embedded PNG alpha mask image of matching dimensions.

### File Header (`0x19` bytes)

| Offset | Type | Field | Description |
|---|---|---|---|
| `0x00` | `14 bytes` | `magic` | Null-terminated ASCII `"ARGBSaveData1\0"` |
| `0x0E` | `2 bytes` | `reserved` | Skipped / unused by decoder |
| `0x10` | `u8` | `type` | Must equal `3` |
| `0x11` | `u32` (LE) | `image_size` | Byte length of the embedded JPEG stream |
| `0x15` | `u32` (LE) | `mask_size` | Byte length of the embedded PNG mask stream |

### Payload Layout

| Offset | Length | Content |
|---|---|---|
| `0x19` | `image_size` | Embedded JPEG image (color RGB data) |
| `0x19 + image_size` | `mask_size` | Embedded PNG image (alpha channel mask) |

The output pixel format is always 32 bpp (`RGBA` in GarEx; `BGRA32` in the reference implementation).

## Decoding Algorithm

1. Verify that the stream contains at least `0x19` (25) bytes.
2. Verify that bytes `0x00..0x0D` equal `"ARGBSaveData1\0"` and byte `0x10` equals `3`.
3. Read `image_size` (`u32` LE) at `0x11` and `mask_size` (`u32` LE) at `0x15`.
   - Validate both lengths are non-zero and fit within the stream bounds starting at `image_offset = 0x19`.
4. **Metadata (`read_meta`)**: Parse the JPEG header starting at `0x19` up to the `SOF` marker to extract `width` and `height`. Validate dimensions with `validate_image_dimensions` and return `ImageMeta(width, height, bpp=32, format="ARGB")`.
5. **Pixel decode (`decode`)**:
   - Decode the embedded baseline/sequential JPEG stream at `[0x19, 0x19 + image_size)` to an 8-bit RGB buffer (handling grayscale 1-component and YCbCr 3-component images, sampling factors, and restart intervals).
   - Validate the PNG signature (`89 50 4E 47 0D 0A 1A 0A`) on the mask slice `[0x19 + image_size, 0x19 + image_size + mask_size)` and decode it with the pure-Python PNG decoder.
   - Verify `mask.width == jpeg.width` and `mask.height == jpeg.height`; raise `CorruptArchiveError` on mismatch.
   - Convert the mask to 8-bit grayscale alpha (using the pixel value directly for `L`, or luminance `(2126*R + 7152*G + 722*B) // 10000` for `RGB`/`RGBA`).
   - Combine the RGB channels from the JPEG and the alpha channel from the PNG mask into a top-down `DecodedImage` with `mode="RGBA"`.

## Writing

Encoding/writing ARGB files is not implemented in the reference format.

## Security & Validation Notes

- Header length, magic string, type byte (`== 3`), non-zero payload sizes, and stream bounds for both JPEG and PNG payloads are validated before parsing.
- Image dimensions and pixel count are checked via `validate_image_dimensions`.
- Unsupported JPEG encodings (e.g., progressive `SOF2`, non-8-bit precision, unsupported component counts) raise `UnsupportedFormatError`.
- JPEG Huffman/DQT/SOS tables, AC coefficient indices, and segment lengths are strictly bounds-checked.
- Embedded PNG mask payloads are validated for signature, chunk bounds, CRCs, dimensions, and bounded zlib decompression.
- Pure Python stdlib only; zero external dependencies.
