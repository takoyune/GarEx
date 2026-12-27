# GTX — MicroVision Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `GTX` |
| Engine | MicroVision |
| Extensions | `.gtx` |
| Signature | `0x30435047` (`"GPC0"` ASCII, little-endian uint32) |
| Bits per Pixel | 32 (BGRA8888, uncompressed) |
| Row Order | Top-down |
| Compression | None |
| Reference | [ImageGPC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/MicroVision/ImageGPC.cs) |

## File Layout

All multi-byte integers are unsigned little-endian.

### Common Header (`0x00`–`0x3F`, 64 bytes)

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"GPC0"` (`0x30435047`). |
| `0x04` | 8 | `uint8[8]` | Unused / reserved header bytes. |
| `0x0C` | 2 | `uint16` | Format flags bitmask (`0x1000` for v1, `0x2000` for v2). |
| `0x0E` | `0x32` | `uint8[50]` | Unused / reserved header bytes. |

### Variant 1 Header (`flags & 0x1000 != 0`, `0x40`–`0x6F`, 48 bytes)

| File Offset | Sub-header Offset | Size | Type | Description |
| --- | --- | --- | --- | --- |
| `0x40` | `0x00` | `0x10` | `uint8[16]` | Reserved bytes. |
| `0x50` | `0x10` | 2 | `uint16` | Image width in pixels. |
| `0x52` | `0x12` | 2 | `uint16` | Image height in pixels. |
| `0x54` | `0x14` | `0x1C` | `uint8[28]` | Reserved bytes. |

> [!NOTE]
> Pixel decoding for Variant 1 (`flags & 0x1000`) is not implemented in the reference format handler. Metadata parsing succeeds, while `decode()` raises `NotImplementedError`.

### Variant 2 Header (`flags & 0x2000 != 0`, `0x40`–`0x8F`, 80 bytes)

| File Offset | Sub-header Offset | Size | Type | Description |
| --- | --- | --- | --- | --- |
| `0x40` | `0x00` | `0x10` | `uint8[16]` | Reserved bytes. |
| `0x50` | `0x10` | 2 | `uint16` | Image width in pixels. |
| `0x52` | `0x12` | 2 | `uint16` | Image height in pixels. |
| `0x54` | `0x14` | 2 | `uint16` | Variant marker / plane count; must equal `1`. |
| `0x56` | `0x16` | `0x3A` | `uint8[58]` | Reserved bytes. |

### Pixel Data (Variant 2)

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x90` | `width * height * 4` | `uint8[]` | Uncompressed top-down BGRA32 pixel data. |

## Decoding Procedure

1. Verify the stream is at least `0x40` bytes long.
2. Read the 4-byte signature at offset `0x00` and verify it equals `b"GPC0"`.
3. Read the 16-bit `flags` field at offset `0x0C`.
4. If `flags & 0x1000` is non-zero:
   - Read the `0x30`-byte Variant 1 header starting at `0x40`.
   - Extract `width` (`uint16` at sub-header offset `0x10`) and `height` (`uint16` at sub-header offset `0x12`).
   - Validate both dimensions are positive and within safe decoder limits.
   - Return metadata with `bpp = 32` and type `0x1000`.
5. Else if `flags & 0x2000` is non-zero:
   - Read the `0x50`-byte Variant 2 header starting at `0x40`.
   - Verify the `uint16` at sub-header offset `0x14` equals `1`.
   - Extract `width` (`uint16` at sub-header offset `0x10`) and `height` (`uint16` at sub-header offset `0x12`).
   - Validate both dimensions are positive and within safe decoder limits.
   - Return metadata with `bpp = 32` and type `0x2000`.
6. Otherwise reject the stream as unsupported/corrupt.
7. To decode Variant 2 pixels, seek to offset `0x90`, read exactly `width * height * 4` bytes (failing on truncation), and swizzle `B, G, R, A` to `R, G, B, A`.

## Validation Notes

- Streams shorter than `0x40` bytes, with a mismatched `b"GPC0"` signature, or with neither `0x1000` nor `0x2000` set in `flags` are rejected with `CorruptArchiveError`.
- Variant 2 headers where the `uint16` at offset `0x54` (sub-header `0x14`) is not `1` are rejected with `CorruptArchiveError`.
- Zero or excessively large dimensions are rejected via `validate_image_dimensions`.
- Truncated sub-headers or pixel buffers raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
