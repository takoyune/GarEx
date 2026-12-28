# PGA — Palette Obfuscated PNG Image Format

## Overview

| Field | Value |
|---|---|
| **Tag** | `PGA` |
| **Description** | Palette obfuscated PNG image |
| **Extensions** | `.pga` |
| **Kind** | Image |
| **Signature (LE u32)** | `0x50414750` (`50 47 41 50`, `"PGAP"`) |
| **XOR Key (8 bytes)** | `"PGAECODE"` (`50 47 41 45 43 4F 44 45`) |
| **Upstream Reference** | https://github.com/morkt/GARbro/blob/master/ArcFormats/Palette/ImagePGA.cs |

## Format Description

PGA is a header-obfuscated wrapper around a standard PNG image stream used by Palette. The first 5 bytes of the standard PNG signature are dropped, bytes `0x05..0x07` are replaced with ASCII `"PGA"`, and the 8 bytes covering the `IHDR` chunk length and chunk type (`png[0x08..0x0F]`) are XORed with the ASCII key `"PGAECODE"`.

| PGA Offset | Length | Original PNG Offset | Transformation |
|---|---|---|---|
| `0x00..0x02` | 3 | `0x05..0x07` | Replaced with `"PGA"` (`50 47 41`) |
| `0x03..0x0A` | 8 | `0x08..0x0F` | XOR with `"PGAECODE"` (covers `IHDR` length + `"IHDR"`) |
| `0x0B..EOF` | var | `0x10..EOF` | Unmodified PNG stream (`IHDR` payload, CRC, remaining chunks through `IEND`) |

Because the first byte of a standard PNG `IHDR` length field (`0x0000000D`) is `0x00`, XORing it with `'P'` (`0x50`) always produces `0x50` (`'P'`), yielding the 4-byte signature `"PGAP"` (`0x50414750` little-endian).

## Decoding Algorithm

1. Validate that the stream is at least 11 bytes long and begins with the 4-byte signature `"PGAP"` (`0x50414750` LE).
2. Read the 11-byte PGA header (`pga[0..10]`).
3. Reconstruct the 16-byte PNG header prefix:
   - Bytes `0..7`: standard PNG signature `89 50 4E 47 0D 0A 1A 0A`.
   - Bytes `8..15`: `pga[3 + i] ^ b"PGAECODE"[i]` for `i` in `0..7`.
4. Append the remaining stream bytes starting at offset `0x0B` (unchanged).
5. Decode the resulting PNG stream (in GarEx, by substituting byte `0x00` with `0xED` and delegating to `PsmImageDecoder`).
   - `read_meta` only needs to read the first 28 bytes of the PGA stream (11-byte header + 13-byte `IHDR` payload + 4-byte `IHDR` CRC).

## Encoding (Reference Note)

To encode a PGA file from a standard PNG byte stream:

1. Overwrite bytes `5..7` with `"PGA"`.
2. XOR bytes `8..15` with `"PGAECODE"`.
3. Write the buffer starting at offset `5` (`png[5:]`).

## Security & Validation Notes

- Streams shorter than the 11-byte header or lacking the `"PGAP"` signature raise `CorruptArchiveError`.
- All PNG chunk lengths, CRC-32 checksums, dimensions, pixel counts, and bounded `IDAT` zlib decompression are enforced by the delegated `PsmImageDecoder`.
- Pure Python stdlib only; no external image libraries required.
