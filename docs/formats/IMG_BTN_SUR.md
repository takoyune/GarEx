# BTN/SUR — TamaSoft ADV System Button Image

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `BTN/SUR` |
| Engine | TamaSoft ADV System |
| Signature | `0x4E544245` (`b"EBTN"` ASCII, little-endian uint32) |
| Embedded Image Signature | `0x52555345` (`b"ESUR"` ASCII, little-endian uint32) |
| Bits per Pixel | 32 (BGRA32) |
| Row Order | Top-down |
| Compression | TamaSoft LZSS (4 KiB ring buffer, big-endian-split offset) |
| Reference | [ImageBTN.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/TamaSoft/ImageBTN.cs) |

## File Layout

A `BTN/SUR` file wraps an embedded `SUR` image behind a small button-table header.
All multi-byte integers are little-endian.

### Outer `EBTN` Header

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"EBTN"` (`0x4E544245`). |
| `0x04` | 4 | `int32` | Entry count (`count`); must be non-negative. |
| `0x08` | `0x28` | `uint8[]` | Button header fields. |
| `0x30` | `count * 4` | `uint32[]` | Button metadata table. |

The embedded `SUR` image starts at byte offset:

```text
sur_offset = 0x30 + count * 4
```

### Embedded `ESUR` Image (relative to `sur_offset`)

| Relative Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Embedded image signature: `b"ESUR"` (`0x52555345`). |
| `0x04` | 4 | `uint32` | Unused / header metadata field. |
| `0x08` | 4 | `uint32` | Image width in pixels. |
| `0x0C` | 4 | `uint32` | Image height in pixels. |
| `0x10` | `0x10` | `uint8[]` | Remaining header bytes before pixel payload. |
| `0x20` | variable | `uint8[]` | LZSS-compressed top-down BGRA32 pixel stream. |

## TamaSoft LZSS Decompression

The pixel stream at `sur_offset + 0x20` decompresses to exactly `width * height * 4` bytes:

- Sliding window: 4096-byte (`0x1000`) zero-initialized ring buffer.
- Initial write position: `frame_pos = 0xFEE`, masked with `0xFFF`.
- Control byte: shifted right one bit per token (LSB-first); reloaded when the sentinel bit reaches `1` (`ctl = read_byte() | 0x100`).
- **Bit = 1 (literal):** read 1 byte `b`, write to output and ring buffer at `frame_pos`.
- **Bit = 0 (back-reference):** read 2 bytes `lo`, `hi`:
  - `offset = (hi >> 4) | (lo << 4)` (12-bit ring buffer offset; differs from standard LZSS byte packing).
  - `count = min(3 + (hi & 0x0F), remaining_output)`.
  - Copy `count` bytes from `frame[offset]` (wrapping modulo `0x1000`), emitting each byte to output and storing it at `frame[frame_pos]`.

## Decoding Procedure

1. Verify the stream is at least 8 bytes long and begins with `b"EBTN"`.
2. Read signed `int32` `count` at offset `0x04`; reject negative values.
3. Compute `sur_offset = 0x30 + count * 4` and verify `sur_offset + 0x10 <= stream_length`.
4. Read the 16-byte embedded header at `sur_offset`: verify signature `b"ESUR"`, read `width` (`+0x08`) and `height` (`+0x0C`), and validate dimensions against safe decoder limits.
5. Verify `sur_offset + 0x20 <= stream_length` and decompress the LZSS stream into `width * height * 4` BGRA32 bytes.
6. Swizzle BGRA32 to top-down RGBA32, preserving the alpha channel.

## Validation Notes

- Truncated `EBTN` or `ESUR` headers, negative `count`, out-of-bounds `sur_offset`, or invalid signatures raise `CorruptArchiveError`.
- Zero or excessively large dimensions are rejected before allocating the output buffer.
- Truncated LZSS control bytes, literals, or back-reference pairs raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
