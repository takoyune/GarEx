# MGF — Malie Engine Image Format

## Overview

| Field | Value |
|---|---|
| **Tag** | `MGF` |
| **Description** | Malie engine image format |
| **Extensions** | `.mgf` |
| **Kind** | Image |
| **Signature (LE u32)** | `0x696C614D` (`4D 61 6C 69` / `"Mali"`) |
| **Header Magic (7 bytes)** | `4D 61 6C 69 65 47 46` (`"MalieGF"`, typically null-padded to 8 bytes as `"MalieGF\0"`) |
| **Upstream Reference** | https://github.com/morkt/GARbro/blob/master/ArcFormats/Malie/ImageMGF.cs |

## Format Description

MGF is a thin header-obfuscated wrapper around a standard PNG image stream used by the Malie visual novel engine. The only difference between an MGF file and a standard PNG file is the 8-byte file signature:

| Offset | Standard PNG | MGF | Meaning |
|---|---|---|---|
| `0x00..0x06` | `89 50 4E 47 0D 0A 1A` | `4D 61 6C 69 65 47 46` (`"MalieGF"`) | Malie image signature |
| `0x07` | `0x0A` | `0x00` (unchecked on read) | Padding byte (written as `\0` on encode) |
| `0x08..EOF` | PNG chunks | PNG chunks | Unmodified PNG chunk stream (`IHDR`, optional `PLTE`/`tRNS`, `IDAT`, `IEND`) |

## Decoding Algorithm

1. Verify that the stream contains at least 8 bytes and that bytes `0x00..0x06` equal ASCII `"MalieGF"`.
2. Replace the 8-byte header at offset `0x00..0x07` with the standard PNG signature (`89 50 4E 47 0D 0A 1A 0A`).
3. Parse the remaining stream starting at offset `0x08` as a standard PNG chunk stream:
   - Read and CRC-verify the first chunk, which must be a 13-byte `IHDR` chunk.
   - Validate dimensions and pixel count via `validate_image_dimensions`.
   - Validate compression, filter, interlace, and `(color_type, bit_depth)` parameters.
   - Collect `PLTE`, `tRNS`, and concatenated `IDAT` payloads until `IEND`.
4. Decompress `IDAT` with a bounded zlib decoder sized to the exact expected raw scanline buffer length.
5. Reverse PNG scanline filters (`None`, `Sub`, `Up`, `Average`, `Paeth`) for progressive or Adam7 interlaced layout.
6. Return a top-down row-major `DecodedImage` in `"L"`, `"RGB"`, or `"RGBA"` mode.

## Encoding (Reference Note)

To encode an MGF file, serialize the image as a standard PNG stream and overwrite the first 8 bytes with ASCII `"MalieGF\0"`.

## Security & Validation Notes

- The 8-byte header length and `"MalieGF"` prefix are strictly validated; malformed or truncated inputs raise `CorruptArchiveError`.
- Chunk lengths, bounds, CRC-32 checksums, dimensions, and decompressed `IDAT` size are enforced by delegating PNG parsing and decoding to `PsmImageDecoder` (after header substitution).
- Metadata reads parse only the `IHDR` chunk at offset `0x08` without buffering the entire file.
- Pure Python stdlib only; zero external dependencies.
