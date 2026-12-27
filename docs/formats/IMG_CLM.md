# CLM — F&C Co. (FC01) Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `CLM` |
| Engine | FC01 (F&C Co.) |
| Extensions | `.clm` |
| Signature | `0x204D4C43` (`"CLM "` ASCII, little-endian uint32) |
| Version | `"1.00"` (4 ASCII bytes at offset `0x04`) |
| Bits per Pixel | 8 (Indexed8 with BgrX palette), 24 (Bgr24), 32 (Bgr32) |
| Row Order | Top-down |
| Compression | FC01 modified LZSS (4096-byte ring buffer, init pos `0xFEE`) |
| Reference | [ImageCLM.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/FC01/ImageCLM.cs) |

## File Layout

All multi-byte integers are little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"CLM "` (`0x204D4C43`). |
| `0x04` | 4 | `char[4]` | Format version string; must equal `b"1.00"`. |
| `0x08` | 8 | `uint8[8]` | Reserved / unused by decoder. |
| `0x10` | 4 | `uint32` | Offset to the image data section (`data_offset`); must be `>= 0x40`. |
| `0x14` | 8 | `uint8[8]` | Reserved / unused by decoder. |
| `0x1C` | 4 | `uint32` | Image width in pixels. |
| `0x20` | 4 | `uint32` | Image height in pixels. |
| `0x24` | 4 | `int32` | Color depth in bits per pixel (`8`, `24`, or `32`). |
| `0x28` | 4 | `int32` | Expected size of the decompressed pixel buffer in bytes (`unpacked_size`). |
| `0x2C` | 20 | `uint8[20]` | Reserved / padding up to `0x40`. |

### Data Section (at `data_offset`)

- **8 bpp (`Indexed8`)**: 256-entry `BgrX` palette (1024 bytes, 4 bytes per entry: `B, G, R, X`, alpha ignored), followed immediately by the LZSS-compressed 8-bit index buffer.
- **24 bpp (`Bgr24`)**: LZSS-compressed `B, G, R` pixel buffer.
- **32 bpp (`Bgr32`)**: LZSS-compressed `B, G, R, X` pixel buffer (4th byte ignored; output is opaque).

## Compression (FC01 Modified LZSS)

- Ring buffer size: `0x1000` (4096 bytes), zero-initialized.
- Initial write position: `0xFEE`.
- Each group begins with an 8-bit control byte processed LSB-first (`bit = 0x01` through `0x80`):
  - **Bit set (`1`)**: read 1 literal byte, emit to output and ring buffer.
  - **Bit clear (`0`)**: read a 16-bit little-endian back-reference word `w`:
    - `offset = w & 0x0FFF` (bits 0–11)
    - `count = (w >> 12) + 3` (bits 12–15, range 3–18)
    - Copy `count` bytes from the ring buffer starting at `offset` (wrapping mod `0x1000`) to both output and ring buffer.

> Note: The back-reference bit packing differs from standard Okumura 1989 LZSS, which stores the high 4 offset bits in bits 12–15 and `count - 3` in bits 8–11.

## Decoding Procedure

1. Verify the stream is at least `0x40` bytes long.
2. Verify signature `b"CLM "` at `0x00` and version `b"1.00"` at `0x04`.
3. Read `data_offset` at `0x10` and verify `0x40 <= data_offset <= stream_length`.
4. Read `width` (`0x1C`), `height` (`0x20`), `bpp` (`0x24`), and `unpacked_size` (`0x28`).
5. Validate dimensions, `bpp in (8, 24, 32)`, and `unpacked_size >= width * height * (bpp // 8)` within safe bounds.
6. Seek to `data_offset`. For 8 bpp, read the 1024-byte `BgrX` palette.
7. Decompress the remaining bytes using the FC01 modified LZSS algorithm up to `unpacked_size` bytes.
8. Verify the decompressed length covers `width * height * (bpp // 8)`.
9. Convert pixels to standard output mode:
   - 8 bpp → `RGB` via palette lookup (alpha ignored)
   - 24 bpp → `RGB` (BGR → RGB)
   - 32 bpp → `RGBA` (BGRX → RGB with alpha forced to `255`)

## Validation Notes

- Invalid signature, unsupported version, or `data_offset < 0x40` are rejected.
- Zero, negative, or oversized dimensions and `unpacked_size` raise `CorruptArchiveError`.
- Unsupported bit depths raise `CorruptArchiveError`.
- Truncated headers, truncated palettes, missing payloads, or short decompressed buffers raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
