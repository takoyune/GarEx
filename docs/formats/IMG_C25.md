# C25 (Foster / BeF) Image Format

- **Tag**: `C25`
- **Description**: BeF game engine image format (ShiinaRio S25 predecessor)
- **Extensions**: `.c25`
- **Color depth**: 32-bit BGRA (decoded to `RGBA` / mode `RGBA`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Foster/ImageC25.cs>

## File Header (`0x0C` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | `signature` | Magic bytes `C25\0` (`0x00353243` little-endian) |
| `0x04` | 4 | `int32` | `count` | Number of entries/frames; must be `> 0` |
| `0x08` | 4 | `uint32` | `frame_offset` | Absolute offset to the first frame metadata header |

## Frame Metadata Header (at `frame_offset`, `0x10` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `uint32` | `width` | Image width in pixels |
| `0x04` | 4 | `uint32` | `height` | Image height in pixels |
| `0x08` | 4 | `int32` | `offset_x` | Horizontal placement offset |
| `0x0C` | 4 | `int32` | `offset_y` | Vertical placement offset |

Immediately following the frame metadata header (`data_offset = frame_offset + 0x10`) is a row offset table of `height` little-endian `uint32` values, each giving the absolute byte offset of the encoded data for that row (top-down order).

## Pixel Data (per row)

The output buffer is a zero-initialized top-down `width * height * 4` byte BGRA surface (skipped pixels remain transparent black `[0, 0, 0, 0]`).

For each row `y` in `0 .. height - 1`:

- Seek to `row_offset[y]`.
- Decode packets until `x == width`:
  - Read control byte `tag` (`uint8`).
  - **Transparent skip run** (`tag <= 0x7F`):
    - `count = tag`. If `count == 0`, read `uint16` little-endian as `count`.
    - Advance `dst` by `count * 4` bytes (leaving those pixels transparent).
  - **Literal pixel run** (`tag > 0x7F`):
    - `count = tag - 0x80`.
    - If `count >= 0x70`:
      - `bpp = 4` (BGRA), `count -= 0x70`.
    - Else:
      - `bpp = 3` (BGR with implicit alpha `0xFF`).
    - If `count == 0`, read `uint16` little-endian as `count`.
    - Read `count` pixels of `bpp` bytes each:
      - For `bpp == 3`: copy `B, G, R` and append `0xFF` as alpha.
      - For `bpp == 4`: copy `B, G, R, A` directly.
  - Advance `x += count`.

The resulting BGRA32 buffer is converted to RGBA32 for output.

## Validation Rules

- Header must be at least `0x0C` bytes long and start with `b"C25\x00"`.
- `count` must be strictly positive (`> 0`).
- `frame_offset` must be `>= 0x0C` and leave room for the 16-byte frame header within the stream.
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- The row offset table (`height * 4` bytes) and every referenced `row_offset` must lie within stream bounds.
- Every packet's decoded `count` must be `> 0` and must not exceed the remaining pixels in the current row (`x + count <= width`).
- Truncated streams while reading packet headers, extended counts, or pixel data raise `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
