# XL24 (Pandora) Image Format

- **Tag**: `XL24`
- **Description**: "Pandora.box" image format
- **Extensions**: `.bmp`
- **Color depth**: 24-bit BGR (emitted as top-down `RGB`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Pandora/ImageXL24.cs>

## Header Layout (`0x10` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `uint32` | `signature` | `0x34324C58` (ASCII `"XL24"`) |
| `0x04` | 4 | `bytes[4]` | `reserved` | Unused by the decoder |
| `0x08` | 4 | `uint32` | `width` | Image width in pixels |
| `0x0C` | 4 | `uint32` | `height` | Image height in pixels |

Compressed pixel data begins immediately at offset `0x10`.

## Decompression Algorithm

The output buffer holds `height * stride` bytes (`stride = width * 3`) in top-down BGR24 order, initialized to zeros. Rows are decoded **bottom-to-top**, starting at `cur_line = (height - 1) * stride` and stepping by `-stride` until `cur_line < 0`.

For each row, initialize `dst = cur_line` and `x = width`. While `x > 0`, read a control byte `ctl`:

| `ctl` | Meaning | Operation |
| --- | --- | --- |
| `0x00` | Skip run | Read `uint8` `n`, set `count = n + 2`, advance `dst += count * 3`, `x -= count` (bytes remain zero before XOR). |
| `0x01` | Skip 1 pixel | Advance `dst += 3`, `x -= 1` (bytes remain zero before XOR). |
| `0x02..0x7F` | Literal run | Read `ctl * 3` raw BGR bytes into `pixels[dst:]`, advance `dst += ctl * 3`, `x -= ctl`. |
| `0x80` | End of row | Set `x = 0` (remaining pixels remain zero before XOR). |
| `0x81..0xFE` | Repeat run | Set `count = ctl - 0x80`, read one 3-byte BGR pixel, repeat it `count` times at `pixels[dst:]`, advance `dst += count * 3`, `x -= count`. |
| `0xFF` | Fill row | Read one 3-byte BGR pixel, repeat it `x` times across the remainder of the row, set `x = 0`. |

After decoding a row, if it is not the first (bottom) row (`prev_line != 0`), XOR each byte in the current row with the corresponding byte in the row immediately below (`pixels[cur_line + i] ^= pixels[prev_line + i]` for `0 <= i < stride`). Then set `prev_line = cur_line` and `cur_line -= stride`.

Finally, convert the top-down BGR24 buffer to RGB24.

## Validation Rules

- Header must be at least `0x10` bytes and start with `b"XL24"`.
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- Control byte counts that exceed the remaining pixels `x` in the current row raise `CorruptArchiveError`.
- Truncated streams while reading control bytes, skip counts, or pixel data raise `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
