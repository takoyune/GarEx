# MSK0 (Cvns / Cmvs) Grayscale Image Format

- **Tag**: `MSK0`
- **Description**: Cvns engine grayscale image format
- **Extensions**: `.msk`
- **Color depth**: 8-bit grayscale (`Gray8` / mode `L`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Cmvs/ImageMSK.cs>

## Header Layout (`0x10` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | `signature` | Magic bytes `MSK0` (`0x304B534D` little-endian) |
| `0x04` | 4 | `uint32` | `reserved` | Unused by the decoder |
| `0x08` | 4 | `uint32` | `width` | Image width in pixels |
| `0x0C` | 4 | `uint32` | `height` | Image height in pixels |

## Pixel Data

- Begins immediately after the header at offset `0x10`.
- Uncompressed 8-bit grayscale pixels stored in top-down row-major order.
- Total pixel payload length is `width * height` bytes (1 byte per pixel).

## Validation Rules

- Header must be at least `0x10` bytes long and start with `b"MSK0"`.
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- Stream must contain at least `width * height` bytes starting at offset `0x10`; truncated streams raise `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
