# GPD/ANKH — Ankh Image Format

- **Tag**: `GPD/ANKH`
- **Extensions**: `gpd`
- **Type**: LZSS-compressed raster image (BGR24, bottom-up)
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Ankh/ImageGPD.cs>

## Header Layout

Up to `0x10` (16) bytes are inspected, little-endian:

| Offset | Size | Type | Description |
|--------|------|------|-------------|
| `0x00` | 4 | `bytes` / `uint32` | Magic signature `0x00647067` (`b"gpd\x00"`) |
| `0x04` | 4 | `uint32` | Image width in pixels |
| `0x08` | 4 | `uint32` | Image height in pixels |
| `0x0C` | 4 | `int32` | Optional padding field; if `0`, pixel stream starts at `0x10`, otherwise it starts at `0x0C` |

## Pixel Data

- **Offset**: `0x0C` (12) if the `int32` at `0x0C` is non-zero; `0x10` (16) if it is zero
- **Compression**: Okumura 1989 LZSS (ring buffer size `0x1000`, initial position `0xFEE`, fill byte `0x00`)
- **Format**: BGR24 (3 bytes per pixel: Blue, Green, Red)
- **Row order**: Bottom-up, tightly packed (stride = `width * 3`)
- **Decompressed size**: `width * height * 3` bytes

## Decoding Notes

1. Read the first 16 bytes and verify the signature matches `b"gpd\x00"`.
2. Read `width` and `height` as unsigned 32-bit little-endian integers at offsets `0x04` and `0x08`.
3. Validate `width` and `height` against positive and maximum dimension/pixel limits.
4. Read the signed 32-bit integer at offset `0x0C`: set `header_size = 12` when non-zero, else `16`.
5. Seek to `header_size` and LZSS-decompress `width * height * 3` bytes.
6. Verify the decompressed length equals `width * height * 3`.
7. Flip rows from bottom-up to top-down order and convert BGR24 to RGB24.

## Limitations

- Encoding/writing is not implemented.
- When `header_size == 12`, the first 4 bytes of the compressed payload are also inspected during header reading, so files smaller than 16 bytes are rejected by the header reader.
