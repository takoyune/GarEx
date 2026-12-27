# TB1 — TinkerBell (Cyberworks) Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `TB1` |
| Engine | TinkerBell (Cyberworks) |
| Extensions | `.tb1` |
| Signature | `0x4641454C` (`"LEAF"` ASCII, little-endian uint32) + `"64K"` at offset `0x04` |
| Bits per Pixel | 24 (BGR24) |
| Row Order | Bottom-up (flipped on decode) |
| Compression | Inverted-bit MSB-first LZSS (4096-byte ring buffer) |
| Reference | [ImageTB1.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Cyberworks/ImageTB1.cs) |

## File Layout

All multi-byte integers are unsigned little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"LEAF"` (`0x4641454C`). |
| `0x04` | 3 | `char[3]` | Format subtype tag: `b"64K"`. |
| `0x07` | 5 | `uint8[5]` | Reserved / ignored header bytes. |
| `0x0C` | 2 | `uint16` | Image width in pixels. |
| `0x0E` | 2 | `uint16` | Image height in pixels. |
| `0x10` | 2 | `uint16` | Bits per pixel (must be `24`). |
| `0x12` | 6 | `uint8[6]` | Reserved / gap bytes before pixel stream. |
| `0x18` | var | `uint8[]` | Inverted-bit LZSS-compressed bottom-up BGR24 pixel data. |

## Decompression (Inverted-Bit LZSS)

The payload starting at offset `0x18` uses a 4096-byte (`0x1000`) sliding-window ring buffer initialized to zeros with initial write cursor `frame_pos = 0xFEE`:

1. Maintain a control byte `bits` and bit mask `bit_mask` (initially `0`).
2. While fewer than `width * height * 3` bytes have been written:
   - Shift `bit_mask >>= 1`.
   - If `bit_mask == 0`, read the next byte, bitwise-invert it (`(~b) & 0xFF`) into `bits`, and reset `bit_mask = 0x80` (MSB-first).
   - If `bits & bit_mask != 0` (literal):
     - Read 1 byte, bitwise-invert it (`(~b) & 0xFF`).
     - Write it to both the output buffer and `frame[frame_pos]`, advancing `frame_pos = (frame_pos + 1) & 0xFFF`.
   - Else (backreference):
     - Read 1 little-endian `uint16`, bitwise-invert it (`(~w) & 0xFFFF`).
     - `count = min((w & 0x0F) + 3, remaining_output)`
     - `offset = (w >> 4) & 0x0FFF`
     - Copy `count` bytes from `frame[offset]` (wrapping modulo `0x1000`) into both the output buffer and `frame[frame_pos]` (wrapping modulo `0x1000`).

## Decoding Procedure

1. Read the first `0x14` (20) bytes of the stream.
2. Verify `header[0x00:0x04] == b"LEAF"` and `header[0x04:0x07] == b"64K"`.
3. Read `width` (`0x0C`), `height` (`0x0E`), and `bpp` (`0x10`).
4. Verify `bpp == 24` and validate `width` and `height` are positive and within safe decoder dimension and pixel-count limits.
5. Seek to offset `0x18` (raising `CorruptArchiveError` if out of bounds).
6. Decompress `width * height * 3` bytes using the inverted-bit LZSS algorithm.
7. Flip the bottom-up BGR24 rows to top-down order.
8. Convert BGR24 to RGB24 and return an `RGB` image.

## Validation Notes

- Streams shorter than `0x14` bytes for metadata, or shorter than `0x18` bytes for pixel decoding, raise `CorruptArchiveError`.
- Mismatched signature (`b"LEAF"`), subtype (`b"64K"`), unsupported `bpp` (anything other than `24`), and invalid/excessive dimensions raise `CorruptArchiveError`.
- Unlike the reference C# implementation where `input.ReadByte()` returning `-1` at EOF is silently inverted to `0`, this decoder checks bounds strictly and raises `CorruptArchiveError` on truncated compressed streams.
- Write support is not implemented in the reference format handler.
