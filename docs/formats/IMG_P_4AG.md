# P/4AG — Xuse/Eternal Obfuscated PNG Image Format

## Overview

| Field | Value |
|---|---|
| **Tag** | `P/4AG` |
| **Description** | Xuse/Eternal obfuscated PNG image |
| **Extensions** | *(none; detected by signature)* |
| **Kind** | Image |
| **Signature (LE u32)** | `0x0A0D474E` (`4E 47 0D 0A`, ASCII `"NG\r\n"`) |
| **Full Magic (6 bytes)** | `4E 47 0D 0A 1A 0A` |
| **Upstream Reference** | https://github.com/morkt/GARbro/blob/master/ArcFormats/Xuse/ImageP.cs |

## Format Description

P/4AG is a minimal header-obfuscated wrapper around a standard PNG image stream used by Xuse/Eternal games. The first two bytes of the standard 8-byte PNG signature (`89 50`, i.e. `\x89P`) are stripped from the beginning of the file; the remainder of the file is an unmodified PNG stream starting at offset `0x02` of the PNG signature:

| PNG Offset | P/4AG Offset | Standard PNG | P/4AG | Meaning |
|---|---|---|---|---|
| `0x00..0x01` | *(omitted)* | `89 50` | *(missing)* | Stripped 2-byte PNG prefix |
| `0x02..0x05` | `0x00..0x03` | `4E 47 0D 0A` (`"NG\r\n"`) | `4E 47 0D 0A` (`"NG\r\n"`) | Format signature (`0x0A0D474E` LE u32) |
| `0x06..0x07` | `0x04..0x05` | `1A 0A` | `1A 0A` | Standard PNG EOF/LF guard |
| `0x08..EOF` | `0x06..EOF` | PNG chunks | PNG chunks | Unmodified PNG chunk stream (`IHDR`, optional `PLTE`/`tRNS`, `IDAT`, `IEND`) |

> Note: Upstream comment in `ImageP.cs` writes `// 'NG\n\r'`, whereas the actual little-endian signature constant `0x0A0D474E` corresponds to bytes `4E 47 0D 0A` (`"NG\r\n"`), matching the standard PNG signature after the stripped `89 50` prefix.

## Decoding Algorithm

1. Verify that the stream starts with the 6-byte P/4AG magic `4E 47 0D 0A 1A 0A`.
2. Reconstruct the obfuscated header:
   - Logically, prepend `89 50` to obtain a standard PNG stream.
   - In GarEx's pure-Python backend, prepend `ED 50` and delegate chunk parsing, CRC verification, zlib decompression, scanline unfiltering, and color conversion to the existing `PsmImageDecoder`.
3. Parse the PNG chunk stream starting immediately after the 6-byte magic (`IHDR`, optional `PLTE`/`tRNS`, `IDAT`, `IEND`).
4. For `read_meta()`, only the 6-byte signature and the 25-byte `IHDR` chunk (`4 + 4 + 13 + 4`) are read and validated, returning `ImageMeta(width, height, bpp, format="P/4AG")`.
5. For `decode()`, decode the full PNG stream into a top-down `DecodedImage` (`"L"`, `"RGB"`, or `"RGBA"`).

## Supported PNG Color Types

Inherited from `PsmImageDecoder`:

| Color Type | Description | Supported Bit Depths | Output Mode |
|---|---|---|---|
| `0` | Grayscale | 1, 2, 4, 8, 16 | `L` (`RGBA` with `tRNS`) |
| `2` | Truecolor RGB | 8, 16 | `RGB` (`RGBA` with `tRNS`) |
| `3` | Indexed Palette | 1, 2, 4, 8 | `RGB` (`RGBA` with `tRNS`) |
| `4` | Grayscale + Alpha | 8, 16 | `RGBA` |
| `6` | Truecolor + Alpha | 8, 16 | `RGBA` |

## Security & Validation Notes

- Signature length and exact 6-byte magic are checked before wrapping.
- All PNG chunk lengths, bounds, CRC-32 checksums, dimensions, and pixel counts are strictly validated by `PsmImageDecoder`.
- `IDAT` decompression is strictly bounded to the expected unfiltered scanline buffer size.
- Pure Python stdlib only; no external dependencies or mutable global state.
