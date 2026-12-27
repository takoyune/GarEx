# ALP/MEGU (Masys) Alpha Channel Bitmap Format

- **Tag**: `ALP/MEGU`
- **Description**: Masys alpha channel bitmap
- **Extensions**: `.alp`
- **Color depth**: 8-bit grayscale (`Gray8` / mode `L`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Masys/ImageALP.cs>

## Header Layout (`0x15` / 21 bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `uint32` | `signature` | Magic `0x64504C41` (`b"ALPd"` little-endian) |
| `0x04` | 1 | `uint8` | `flag` | Must be `0x00` |
| `0x05` | 4 | `uint32` | `width` | Image width in pixels |
| `0x09` | 4 | `uint32` | `height` | Image height in pixels |
| `0x0D` | 4 | `bytes` | `reserved` | Unused by the decoder |
| `0x11` | 4 | `uint32` | `unpacked_size` | Uncompressed byte length of the pixel stream |

## Pixel Data

- Begins at offset `0x15` immediately after the 21-byte header.
- Stored top-down as an RLE-encoded stream of 8-bit grayscale alpha values.
- Each token begins with a 1-byte control value `ctl`:
  - The decoded sample value is computed as `val = ((ctl & 0x7F) * 0xFF // 0x40) & 0xFF` (mapping `0x00..0x40` onto `0x00..0xFF` with 8-bit wrap on values above `0x40`).
  - If bit 7 (`ctl & 0x80`) is **set**: read a little-endian `uint16` repeat `count` and emit `val` repeated `count` times.
  - If bit 7 (`ctl & 0x80`) is **clear**: emit a single pixel with value `val`.
- Decoding stops once `unpacked_size` bytes have been written or the input stream reaches EOF. Any unfilled tail bytes remain `0x00`.

## Validation Rules

- Stream must be at least `0x15` bytes long and begin with `b"ALPd"` (`0x64504C41`).
- Header byte `0x04` must equal `0x00`.
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- `unpacked_size` must be at least `width * height` and must not exceed `MAX_IMAGE_PIXELS`.
- A run-length repeat (`ctl & 0x80`) requires 2 bytes for the `uint16` count, and `dst + count` must not exceed `unpacked_size`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
- If `unpacked_size` is larger than `width * height`, the output is sliced to the first `width * height` bytes for top-down grayscale image representation.
