# MAL (Valkyria) Mask Image Format

- **Tag**: `MAL`
- **Description**: Valkyria mask image format
- **Extensions**: `.mal`
- **Color depth**: 8-bit grayscale (`Gray8` / mode `L`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Valkyria/ImageMAL.cs>

## Header Layout (`0x0E` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | `signature` | Magic bytes `MICO` (`0x4F43494D` little-endian) |
| `0x04` | 5 | `char[5]` | `sub_signature` | ASCII `MSK00` |
| `0x09` | 1 | `uint8` | `reserved` | Unused by the decoder |
| `0x0A` | 2 | `uint16` | `width` | Image width in pixels |
| `0x0C` | 2 | `uint16` | `height` | Image height in pixels |

## Pixel Data (RLE)

- Begins immediately after the header at offset `0x0E`.
- Encodes `width * height` 8-bit grayscale pixels in top-down row-major order.
- Repeats packets until `width * height` pixels have been written:
  - Read a little-endian `uint16` control word `count`.
  - If `count > 0x7FFF` (literal run):
    - Mask off the high bit: `length = count & 0x7FFF`.
    - Read `length` raw bytes directly into the output pixel buffer.
  - Otherwise (fill run):
    - Read a single `uint8` value `c`.
    - Write `c` into the next `count` output pixels.

## Validation Rules

- Header must be at least `0x0E` bytes long, start with `b"MICO"`, and contain `b"MSK00"` at offset `0x04`.
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- Control packets with length `0` (either `0x0000` or `0x8000`) are rejected with `CorruptArchiveError` to prevent infinite loops.
- Packets whose length would write past `width * height` bytes raise `CorruptArchiveError`.
- Truncated headers, control words, fill bytes, or literal payloads raise `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
