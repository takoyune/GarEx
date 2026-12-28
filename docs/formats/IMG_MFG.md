# MFG — Silky RGB Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `MFG` |
| Engine | Silky |
| Extensions | `.mfp` |
| Signatures | `b"MFG_"` (`0x5F47464D`), `b"MFGA"` (`0x4147464D`), `b"MFGC"` (`0x4347464D`) |
| Bits per Pixel | 24 (BGR24) or 32 (BGRA32), uncompressed |
| Row Order | Top-down |
| Compression | None |
| Reference | [ImageMFG.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ImageMFG.cs) |

## File Layout

All multi-byte integers are unsigned 32-bit little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 3 | `char[3]` | Magic prefix: `b"MFG"`. |
| `0x03` | 1 | `uint8` | Variant identifier: `ord('_')`, `ord('A')`, or `ord('C')`. |
| `0x04` | 4 | `uint32` | Pixel buffer byte size (`data_size`); must equal `stride * height`. |
| `0x08` | 4 | `uint32` | Image width in pixels. |
| `0x0C` | 4 | `uint32` | Image height in pixels. |
| `0x10` | 4 | `uint32` | Row stride in bytes; must satisfy `stride >= width`. |

### Optional Row Skip Table (`MFGA` / `MFGC`)

When the variant byte at offset `0x03` is not `ord('_')`, the 20-byte (`0x14`) header is followed by `height` variable-length records—one per scanline:

| Field | Size | Type | Description |
| --- | --- | --- | --- |
| `n` | 4 | `uint32` | Number of 8-byte entries for this row. |
| `entries` | `n * 8` | `uint8[]` | Per-row metadata entries (skipped during image decoding). |

### Pixel Data

Immediately after the header (for `MFG_`) or after the row skip table (for `MFGA` and `MFGC`) lies `stride * height` bytes of uncompressed, top-down pixel data:

- If `bpp == 24` (`(stride * 8) // width == 24`): rows are stored as BGR24.
- Otherwise (`bpp == 32`): rows are stored as BGRA32.

## Decoding Procedure

1. Verify the stream is at least `0x14` (20) bytes long.
2. Read the 4-byte signature at offset `0x00` and verify it is one of `b"MFG_"`, `b"MFGA"`, or `b"MFGC"`.
3. Read `data_size`, `width`, `height`, and `stride` as little-endian `uint32` values.
4. Validate `width` and `height` are positive and within safe decoder limits.
5. Verify `stride >= width` and `stride * height == data_size`.
6. Compute `bpp = (stride * 8) // width` and verify it is 24 or 32 (and that `stride >= width * (bpp // 8)`).
7. Seek to offset `0x14`. If the variant byte is not `ord('_')`, repeat `height` times: read `n` (`uint32` LE) and advance `n * 8` bytes with bounds checking.
8. Read exactly `stride * height` bytes of pixel data (failing on truncation).
9. Repack rows if `stride > width * channels`, then convert BGR24 to RGB24 (for 24 bpp) or BGRA32 to RGBA32 (for 32 bpp).

## Validation Notes

- Unknown signatures, truncated headers, invalid or excessive dimensions, `stride < width`, mismatched `data_size`, unsupported bit depths, out-of-bounds skip tables, and truncated pixel payloads raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
