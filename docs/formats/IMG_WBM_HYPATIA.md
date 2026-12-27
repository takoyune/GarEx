# WBM/HYPATIA (Hypatia Bitmap) Image Format

- **Tag**: `WBM/HYPATIA`
- **Description**: Hypatia bitmap format
- **Extensions**: `.wbm`
- **Color depth**: 8-bit grayscale (`Gray8` / mode `L`) or 8-bit indexed RGB (`Indexed8` / mode `RGB`) when a sidecar `data.act` palette is present
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Hypatia/ImageWBM.cs>

## Header Layout (`0x0C` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | `signature` | Magic bytes `!WBM` (`0x4D425721` little-endian) |
| `0x04` | 2 | `uint16` | `width` | Image width in pixels |
| `0x06` | 2 | `uint16` | `height` | Image height in pixels |
| `0x08` | 4 | `bytes` | `reserved` | Unused by the decoder |

## Pixel Data

- Begins immediately after the header at offset `0x0C` (12).
- Uncompressed 8-bit pixel indices stored in top-down row-major order.
- Total pixel payload length is `width * height` bytes (1 byte per pixel).

## External Palette (`data.act`)

- When decoding from a filesystem path, the decoder checks for a sibling file named `data.act` in the same directory as the `.wbm` file.
- If `data.act` exists, it is read as a raw 256-entry RGB palette (`0x100 * 3 = 768` bytes, ordered `R, G, B` per entry), and the 8-bit indices are expanded into 24-bit `RGB` output.
- If `data.act` is absent (or when decoding from an in-memory buffer with no filesystem path), pixel values are returned as 8-bit grayscale (`L`).

## Validation Rules

- Header must be at least 12 bytes long and start with `b"!WBM"`.
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- Stream must contain at least `width * height` bytes starting at offset 12; truncated streams raise `CorruptArchiveError`.
- If a sibling `data.act` file exists, it must contain at least 768 bytes; truncated palettes raise `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
- The reference format notes `.dat` as a commented-out extension; only `.wbm` is registered.
