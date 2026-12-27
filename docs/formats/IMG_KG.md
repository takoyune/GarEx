# KG (Interheart) Image Format

- **Tag**: `KG`
- **Description**: Interheart image format
- **Extensions**: `.kg`
- **Color depth**: 32-bit BGRA (decoded to `RGBA` / mode `RGBA`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Interheart/ImageKG.cs>

## Header Layout (`0x0C` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | `signature` | Magic bytes `GCGK` (`0x4B474347` little-endian) |
| `0x04` | 2 | `uint16` | `width` | Image width in pixels |
| `0x06` | 2 | `uint16` | `height` | Image height in pixels |
| `0x08` | 4 | `int32` | `packed_size` | Must be greater than `0` |

## Row Offset Table

Immediately following the 12-byte header at offset `0x0C`:

- `height` consecutive `uint32` little-endian values (`offset_table[0..height-1]`).
- Let `base_offset = 0x0C + height * 4` (the byte offset immediately after the row offset table).
- Each row `y`'s encoded stream starts at `base_offset + offset_table[y]`.

## Pixel Data

- The output buffer is a zero-initialized top-down `width * height * 4` byte BGRA surface (transparent black `[0, 0, 0, 0]`).
- For each row `y` from `0` to `height - 1`:
  - Seek to `base_offset + offset_table[y]`.
  - Initialize row column counter `x = 0` and decode packets while `x < width`:
    - Read `uint8` `alpha`.
    - Read `uint8` `count`. If `count == 0`, set `count = 0x100` (`256`).
    - If `alpha == 0`:
      - Advance destination offset by `count * 4` bytes, leaving those pixels transparent `[0, 0, 0, 0]`.
    - Else (`alpha != 0`):
      - Read `count` RGB triplets (`R`, `G`, `B`, 3 bytes per pixel) from the stream.
      - Write each pixel as BGRA `[B, G, R, alpha]` (equivalent to RGBA `[R, G, B, alpha]`) and advance destination offset by 4 bytes per pixel.
    - Increment `x += count`.
- The decoded BGRA32 surface is emitted as top-down `RGBA`.

## Validation Rules

- Header must be at least 12 bytes long and start with `b"GCGK"`.
- `packed_size` must be strictly positive (`> 0`).
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- The row offset table must be completely present within the stream.
- Each row offset `base_offset + offset_table[y]` must lie within stream bounds.
- A packet run must not exceed the row width (`x + count <= width`) or overflow the pixel buffer.
- Truncated streams while reading packet headers or RGB triplets raise `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
