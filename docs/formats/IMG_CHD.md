# CHD (ShiinaRio / Forest) Image Format

- **Tag**: `CHD`
- **Description**: Forest image format (ShiinaRio images predecessor)
- **Extensions**: `.chd`
- **Color depth**: 8-bit grayscale (`Gray8` / mode `L`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/ShiinaRio/ImageCHD.cs>

## File Layout

### Header (`0x0C` bytes + offset table)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `uint32` | `signature` | Magic `0x00444843` (`b"CHD\x00"` little-endian) |
| `0x04` | 4 | `int32` | `count` | Number of offset table entries (`0 <= count <= 0xFFFFF`) |
| `0x08` | 4 | `int32` | `reserved` | Skipped by the decoder |
| `0x0C` | `count * 4` | `uint32[]` | `offsets` | Scanned sequentially for the first non-zero `first_offset` |

### Frame Metadata (at `first_offset`, `0x10` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `+0x00` | 4 | `uint32` | `width` | Image width in pixels |
| `+0x04` | 4 | `uint32` | `height` | Image height in pixels |
| `+0x08` | 4 | `int32` | `offset_x` | Horizontal display offset |
| `+0x0C` | 4 | `int32` | `offset_y` | Vertical display offset |

### Row Offset Table (at `first_offset + 0x10`)

- Contains `height` little-endian `uint32` file offsets (`rows[0..height-1]`), one per scanline.

## Pixel Decoding

For each row `y` from `0` to `height - 1`:

1. Seek to `rows[y]`.
2. Initialize `dst = y * width` and remaining width `w = width`.
3. While `w > 0`:
   - Read `skip = u8`. If `skip == 0xFF`, read `skip = u16` (little-endian).
   - Compute `x = w - skip`. If `x == 0`, stop decoding this row.
   - Read `lit = u8`. If `lit == 0`, read `lit = u16` (little-endian).
   - Read `lit` bytes into `output[dst : dst + lit]`, adding `0x57` (wrapping mod `256`) to each byte.
   - Advance `dst += lit` and set `w = x - lit`.

## Validation Rules

- Stream must begin with `b"CHD\x00"` (`0x00444843`).
- `count` must satisfy `0 <= count <= 0xFFFFF`.
- A non-zero `first_offset` must be found within the offset table before EOF, and `first_offset + 0x10` must be within bounds.
- `width` and `height` must pass `validate_image_dimensions`.
- The row offset table (`height * 4` bytes) and every row offset `rows[y]` must lie within the stream.
- `skip` must not exceed `w`, `lit` must not exceed `x`, and zero-progress pairs (`skip == 0 and lit == 0`) are rejected to prevent infinite loops.

## Notes

- In the reference `ImageCHD.cs`, `ReadMetaData` assigns `info.BPP = 32` while `Read` returns `PixelFormats.Gray8` (8-bit grayscale). This port outputs mode `"L"` with `bpp=8` in `ImageMeta` to reflect the actual decoded pixel format.
- Encoding (`Write`) is not implemented in the reference decoder.
- Per the reference `Unpack()` loop, `skip` decrements the remaining scanline counter `w` without advancing `dst`.
