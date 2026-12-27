# ANT (Studio e.go!) Bitmap Image Format

- **Tag**: `ANT`
- **Description**: Studio e.go! bitmap format
- **Extensions**: `.ant`
- **Color depth**: 32-bit BGRA (decoded to `RGBA` / mode `RGBA`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/StudioEgo/ImageANT.cs>

## Header Layout (`0x18` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | `signature` | Magic bytes `ANTI` (`0x49544E41` little-endian) |
| `0x04` | 8 | `uint8[8]` | `reserved` | Unused by the decoder |
| `0x0C` | 4 | `uint32` | `width` | Image width in pixels |
| `0x10` | 4 | `uint32` | `height` | Image height in pixels |
| `0x14` | 4 | `uint8[4]` | `reserved2` | Unused by the decoder |

## Pixel Data

- Begins immediately after the header at offset `0x18`.
- The output buffer is a zero-initialized top-down `width * height * 4` byte BGRA surface (transparent black `[0, 0, 0, 0]`).
- Data is encoded as a sequence of alpha-keyed packets across `height` rows:
  - Read a 1-byte alpha value `a`.
  - If `a == 0`:
    - Read a 1-byte skip count `count`.
    - If `count == 0`, end the current row (`break` to the next `y` iteration).
    - Otherwise, advance the destination byte offset by `count * 4`, leaving those skipped pixels as transparent `[0, 0, 0, 0]`.
  - If `a != 0`:
    - Read 3 bytes (`B`, `G`, `R`).
    - Write `[B, G, R, a]` at the current destination offset and advance by 4 bytes.
- The loop stops for each row when a `[0x00, 0x00]` marker is encountered or when the destination offset reaches the end of the pixel buffer (`width * height * 4`).
- The resulting BGRA32 buffer is converted to RGBA32 for output.

## Validation Rules

- Header must be at least `0x18` bytes long and start with `b"ANTI"`.
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- Truncated streams while reading packet alpha, skip count, or RGB bytes raise `CorruptArchiveError`.
- A transparent skip run that advances the destination offset past `width * height * 4` raises `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
