# PSM — Obfuscated PNG Image Format

## Overview

| Field | Value |
|---|---|
| **Tag** | `PSM` |
| **Description** | Obfuscated PNG image |
| **Extensions** | `.psm` |
| **Kind** | Image |
| **Signature (LE u32)** | `0x474E50ED` (`ED 50 4E 47`) |
| **Full Magic (8 bytes)** | `ED 50 4E 47 0D 0A 1A 0A` |
| **Upstream Reference** | https://github.com/morkt/GARbro/blob/master/ArcFormats/ImagePSM.cs |

## Format Description

PSM is a thin header-obfuscated wrapper around a standard PNG image stream. The only difference between a PSM file and a standard PNG file is the very first byte of the 8-byte PNG signature:

| Offset | Standard PNG | PSM | Meaning |
|---|---|---|---|
| `0x00` | `0x89` | `0xED` | Obfuscated signature byte |
| `0x01..0x03` | `50 4E 47` (`"PNG"`) | `50 4E 47` (`"PNG"`) | Format identifier |
| `0x04..0x07` | `0D 0A 1A 0A` | `0D 0A 1A 0A` | Standard PNG line-ending/EOF guard |
| `0x08..EOF` | PNG chunks | PNG chunks | Unmodified PNG chunk stream (`IHDR`, optional `PLTE`/`tRNS`, `IDAT`, `IEND`) |

## Decoding Algorithm

1. Verify that the stream starts with the 8-byte PSM magic `ED 50 4E 47 0D 0A 1A 0A`.
2. Deobfuscate the stream header by replacing byte `0x00` (`0xED`) with `0x89`.
3. Parse the remaining bytes starting at offset `0x08` as a standard PNG chunk stream:
   - Each chunk consists of a 4-byte big-endian payload length, a 4-byte ASCII chunk type, `length` payload bytes, and a 4-byte big-endian CRC-32 computed over `chunk_type + payload`.
   - The first chunk must be `IHDR` (length 13).
   - Validate image dimensions against GarEx safety limits (`validate_image_dimensions`).
   - Validate `compression == 0`, `filter_method == 0`, `interlace in (0, 1)`, and valid `(color_type, bit_depth)` pairs.
   - Collect `PLTE` (palette), `tRNS` (transparency), and concatenated `IDAT` payloads until `IEND`.
4. Decompress `IDAT` with a bounded zlib decoder (`safe_zlib_decompress`) sized to the exact expected raw scanline buffer length.
5. Reverse PNG scanline filters (`None`, `Sub`, `Up`, `Average`, `Paeth`) for progressive (`interlace == 0`) or Adam7 (`interlace == 1`) layout.
6. Convert decoded samples to top-down row-major pixel data in `"L"`, `"RGB"`, or `"RGBA"` mode.

## Supported PNG Color Types

| Color Type | Description | Supported Bit Depths | Output Mode |
|---|---|---|---|
| `0` | Grayscale | 1, 2, 4, 8, 16 | `L` (`RGBA` with `tRNS`) |
| `2` | Truecolor RGB | 8, 16 | `RGB` (`RGBA` with `tRNS`) |
| `3` | Indexed Palette | 1, 2, 4, 8 | `RGB` (`RGBA` with `tRNS`) |
| `4` | Grayscale + Alpha | 8, 16 | `RGBA` |
| `6` | Truecolor + Alpha | 8, 16 | `RGBA` |

16-bit channels are downsampled to 8-bit by keeping the most significant byte. Sub-byte grayscale values (1, 2, 4-bit) are scaled linearly to `[0, 255]`.

## Encoding (Reference Note)

To encode a PSM file, write a standard PNG image and overwrite byte `0x00` (`0x89`) with `0xED`.

## Security & Validation Notes

- All chunk lengths, offsets, and CRC-32 checksums are strictly validated against the stream length.
- Image dimensions and total pixel count are enforced via `validate_image_dimensions`.
- `IDAT` decompression is strictly bounded to the exact expected unfiltered scanline buffer size to prevent zip-bomb amplification.
- Pure Python stdlib only (`struct`, `zlib`); no external image libraries required.
