# MSK/ANKH (Ankh) Bitmap Format

- **Tag**: `MSK/ANKH`
- **Description**: Ankh bitmap format
- **Extensions**: `.msk`
- **Color depth**: 8-bit grayscale (`Gray8` / mode `L`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Ankh/ImageMSK.cs>

## Header Layout (`0x10` bytes inspected)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `uint32` | `signature` | Magic `0x006B736D` (`b"msk\x00"` little-endian) |
| `0x04` | 4 | `uint32` | `width` | Image width in pixels |
| `0x08` | 4 | `uint32` | `height` | Image height in pixels |
| `0x0C` | 4 | `int32` | `header_flag` | If non-zero, compressed data starts at offset `12` (`0x0C`); if zero, starts at offset `16` (`0x10`) |

## Pixel Data

- Begins at offset `12` when `header_flag != 0`, or at offset `16` when `header_flag == 0`.
- Compressed using standard Okumura 1989 LZSS:
  - Ring buffer size: `0x1000` (4096 bytes)
  - Initial write position: `0xFEE`
  - Initial fill value: `0x00`
  - Control byte: LSB-first (bit `1` = literal byte, bit `0` = 2-byte back-reference `((hi & 0xF0) << 4) | lo`, length `3 + (hi & 0x0F)`)
- Decompresses to `width * height` bytes of 8-bit grayscale pixels.
- Pixels are stored **bottom-up** (last scanline first) and are flipped vertically into top-down row-major order during decoding.

## Validation Rules

- Header must be at least `0x10` bytes long and begin with `b"msk\x00"` (`0x006B736D`).
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- Stream must contain compressed payload bytes after `header_size` (`12` or `16`).
- Decompressed pixel buffer must contain at least `width * height` bytes; truncated streams raise `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
- When `header_flag != 0`, bytes `0x0C..0x0F` are part of the LZSS stream itself rather than a separate header field.
