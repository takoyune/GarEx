# KGP (KScript) RGB Image Format

- **Tag**: `KGP`
- **Description**: KScript engine RGB image format
- **Extensions**: `.kgp`
- **Color depth**: Embedded PNG (supports all standard PNG color depths and alpha)
- **Endianness**: Little-endian header; big-endian embedded PNG chunks
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/KScript/ImageKGP.cs>

## Header Layout (`0x1C` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | `signature` | Magic bytes `GRPH` (`0x48505247` little-endian) |
| `0x04` | 1 | `uint8` | `key_a` | First XOR key byte |
| `0x05` | 1 | `uint8` | `key_b` | Second XOR key byte (`key = key_a ^ key_b`) |
| `0x06` | 2 | `uint8[2]` | `reserved` | Unused by the decoder |
| `0x08` | 4 | `int32` | `data_length` | Declared length of the payload in bytes |
| `0x0C` | 1 | `uint8` | `has_extra` | Non-zero if extra metadata / offsets precede image data |
| `0x0D` | 3 | `uint8[3]` | `reserved2` | Unused by the decoder |
| `0x10` | 4 | `int32` | `extra_size` | Used when `has_extra != 0` to compute `data_offset` |
| `0x14` | 4 | `int32` | `offset_x` | Horizontal canvas offset when `has_extra != 0` |
| `0x18` | 4 | `int32` | `offset_y` | Vertical canvas offset when `has_extra != 0` |

## Payload Offset & Coordinates

- Default values when `has_extra == 0`:
  - `data_offset = 0x14`
  - `offset_x = 0`
  - `offset_y = 0`
  - In this case bytes `0x14..0x1C` are the first 8 bytes of the XOR-encoded PNG signature.
- When `has_extra != 0`:
  - `data_offset = 0x14 + (extra_size // 0x10) * 0x18` (integer division)
  - `offset_x = int32_le(header[0x14:0x18])`
  - `offset_y = int32_le(header[0x18:0x1C])`

## Pixel Data

- Starting at `data_offset`, the stream contains a standard PNG image obfuscated byte-for-byte with a single-byte XOR key:
  `key = header[0x04] ^ header[0x05]`.
- After XOR decoding, the stream begins with the 8-byte PNG signature (`\x89PNG\r\n\x1a\n`) followed by standard PNG chunks (`IHDR`, optional `PLTE`/`tRNS`, `IDAT`, `IEND`).
- Width, height, BPP, and pixel data are decoded directly from the embedded PNG stream.

## Validation Rules

- Header must be at least `0x1C` bytes long and start with `b"GRPH"`.
- `data_length` must be non-negative, and when stream length is known, `data_offset + data_length` must not exceed stream length.
- When `has_extra != 0`, `extra_size` must be non-negative.
- `data_offset` must lie within the stream with enough bytes for the embedded PNG signature (8 bytes) and `IHDR` chunk (25 bytes).
- After XOR decoding, the payload must begin with the standard PNG signature `b"\x89PNG\r\n\x1a\n"`.
- Embedded PNG chunks, CRCs, dimensions, and scanlines are validated by the PNG decoder; invalid data raises `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
