# BMP/RLE (Interheart) Image Format

- **Tag**: `BMP/RLE`
- **Description**: Candy Soft RLE-compressed bitmap
- **Extensions**: `.bmp`
- **Color depth**: 24-bit RGB (decompressed to 24-bit BGR BMP, emitted as top-down `RGB`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Interheart/ImageBMP.cs>

## Header Layout (`0x26` bytes)

The file begins with an 8-byte ASCII signature followed by the embedded Windows BMP header (starting at offset `0x08`).

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 8 | `char[8]` | `signature` | ASCII `"BMP24RLE"` |
| `0x08` | 2 | `char[2]` | `bfType` | Embedded BMP magic `"BM"` |
| `0x0A` | 4 | `int32` | `unpacked_size` | BMP `bfSize` (total uncompressed BMP size in bytes) |
| `0x12` | 4 | `int32` | `header_size` | BMP `bfOffBits` (size of BMP header copied verbatim) |
| `0x1A` | 4 | `uint32` | `width` | BMP `biWidth` in pixels |
| `0x1E` | 4 | `uint32` | `height` | BMP `biHeight` in pixels |
| `0x24` | 2 | `uint16` | `bpp` | BMP `biBitCount` (24 for `BMP24RLE`) |

## Decompression Algorithm

1. Allocate `output` of length `unpacked_size`.
2. Seek to offset `0x08` and copy `header_size` bytes verbatim into `output[0:header_size]`.
3. Set `dst = header_size`.
4. Read the first 3-byte pixel triplet `(r, g, b)` from the compressed stream.
5. While `dst + 3 <= len(output)`:
   - Write the pixel to `output` in BMP BGR order: `(b, g, r)`, advancing `dst += 3`.
   - Read the next 3-byte triplet `next`.
   - If `next == (r, g, b)`:
     - If `dst + 3 > len(output)`, stop.
     - Write a second copy `(b, g, r)` to `output`, advancing `dst += 3`.
     - Read a little-endian `uint16` `count`.
     - Write `count` additional copies of `(b, g, r)` to `output`, advancing `dst += count * 3`.
     - Read the next 3-byte triplet `next` (if more pixels remain).
   - Set current triplet to `next`.
6. Interpret the resulting `output` buffer as a standard bottom-up 24-bit Windows BMP (4-byte-aligned row stride `((width * 3 + 3) & ~3)`) and emit top-down `RGB` pixels.

## Validation Rules

- Stream header must be at least `0x26` bytes and begin with `b"BMP24RLE"`.
- Embedded BMP header at offset `0x08` must begin with `b"BM"`.
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- `bpp` must be `24`.
- `header_size` must be at least `26` bytes.
- `unpacked_size` must be greater than `header_size`, within `DEFAULT_MAX_DECOMPRESS_SIZE`, and large enough to hold `header_size + stride * height`.
- Truncated streams or RLE runs overflowing `unpacked_size` raise `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
- The reference comment notes that `"BMP08RLE"` and `"BMP16RLE"` use the same algorithm with different pixel sizes, though only `"BMP24RLE"` is accepted by the format detector.
