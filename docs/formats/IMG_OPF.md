# OPF — HCSystem Engine Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `OPF` |
| Engine | HCSystem |
| Extensions | `.opf` |
| Signature | `0x2046504F` (`"OPF "` ASCII, little-endian uint32) |
| Bits per Pixel | 24 (BGR24) or 32 (BGRA32), uncompressed |
| Row Order | Top-down |
| Compression | None |
| Reference | [ImageOPF.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/HCSystem/ImageOPF.cs) |

## File Layout

The header is 32 bytes (`0x20`). All multi-byte integers are little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"OPF "` (`0x2046504F`). |
| `0x04` | 4 | `uint32` | Image width in pixels. |
| `0x08` | 4 | `uint32` | Image height in pixels. |
| `0x0C` | 4 | `int32` | Bits per pixel (`24` for BGR24, `32` for BGRA32). |
| `0x10` | 4 | `int32` | Byte stride between consecutive scanlines. |
| `0x14` | 4 | `int32` | Offset from start of file to pixel payload (must be `>= 0x20`). |
| `0x18` | 4 | `int32` | Length of pixel payload in bytes. |
| `0x1C` | 4 | `bytes` | Reserved / unused header bytes. |
| `data_offset` | `data_length` | `uint8[]` | Uncompressed top-down BGR24 or BGRA32 scanlines with `stride` bytes per row. |

## Decoding Procedure

1. Verify the stream is at least `0x20` bytes long.
2. Check that the signature at offset `0x00` equals `b"OPF "`.
3. Read `width`, `height`, `bpp`, `stride`, `data_offset`, and `data_length`.
4. Validate `width` and `height` are positive and within safe decoder limits.
5. Verify `bpp` is `24` or `32`, `data_offset >= 0x20`, `data_length > 0`, and `stride >= width * (bpp // 8)`.
6. Verify `data_length >= stride * (height - 1) + width * (bpp // 8)` and `data_offset + data_length` does not exceed stream length.
7. Seek to `data_offset` and read `data_length` bytes.
8. If `stride` exceeds `width * channels`, strip per-row padding to produce tightly packed scanlines.
9. Swizzle `BGR` to `RGB` (24 bpp) or `BGRA` to `RGBA` (32 bpp, preserving alpha).

## Validation Notes

- The reference reader rejects metadata when `BPP > 32` or `DataOffset < 32`, and throws on any bit depth other than `24` or `32`.
- Invalid signatures, truncated headers, invalid dimensions, unsupported bit depths, undersized strides, or out-of-bounds payloads raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
