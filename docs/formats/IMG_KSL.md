# KSL (KScript) Grayscale Image Format

- **Tag**: `KSL`
- **Description**: KScript engine grayscale image format
- **Extensions**: `.ksl`
- **Color depth**: 8-bit grayscale (`Gray8` / mode `L`)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/KScript/ImageKSL.cs>

## Header Layout (`0x14` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | `signature` | Magic bytes `KSLM` (`0x4D4C534B` little-endian) |
| `0x04` | 1 | `uint8` | `key_a` | First key byte |
| `0x05` | 1 | `uint8` | `key_b` | Second key byte (`key = key_a ^ key_b`) |
| `0x06` | 2 | `uint8[2]` | `reserved` | Unused by the decoder |
| `0x08` | 4 | `int32` | `data_length` | Length of XOR-encoded pixel payload in bytes |
| `0x0C` | 4 | `uint32` | `width` | Image width in pixels |
| `0x10` | 4 | `uint32` | `height` | Image height in pixels |

## Pixel Data

- Begins immediately after the header at offset `0x14`.
- Stored as `data_length` bytes of 8-bit grayscale pixels in top-down row-major order.
- Each byte is obfuscated with a single-byte XOR key derived from the header:
  `key = header[0x04] ^ header[0x05]`.
- Decoding XORs each payload byte with `key` and takes the first `width * height` bytes (1 byte per pixel).

## Validation Rules

- Header must be at least `0x14` bytes long and start with `b"KSLM"`.
- `width` and `height` must pass `validate_image_dimensions` (`> 0`, `<= MAX_IMAGE_DIM`, `width * height <= MAX_IMAGE_PIXELS`).
- `data_length` must be non-negative and at least `width * height`.
- Stream must contain at least `data_length` bytes starting at offset `0x14`; truncated streams raise `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
- If `data_length` exceeds `width * height`, bounds are validated against `data_length` and the decoded pixel buffer is truncated to `width * height` bytes.
