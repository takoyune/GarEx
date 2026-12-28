# AMAP — TanukiSoft Bitmap Format

- **Tag**: `AMAP`
- **Extensions**: `af`
- **Type**: LZSS-compressed raster image (8-bit grayscale, top-down)
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/TanukiSoft/ImageAF.cs>

## Header Layout

A `0x14` (20) byte header is inspected, little-endian:

| Offset | Size | Type | Description |
|--------|------|------|-------------|
| `0x00` | 4 | `bytes` / `uint32` | Magic signature `0x50414D41` (`b"AMAP"`) |
| `0x04` | 2 | `uint16` | Image width in pixels |
| `0x06` | 2 | `uint16` | Image height in pixels |
| `0x08` | 8 | `bytes` | Reserved / unused header bytes |
| `0x10` | 4 | `int32` | Uncompressed pixel payload size in bytes |

## Pixel Data

- **Offset**: `0x14` (20), immediately following the 32-bit `unpacked_size` field at `0x10`
- **Compression**: Modified Okumura-style LZSS:
  - Ring buffer size: `0x1000` (4096 bytes), zero-filled
  - Initial ring buffer write position: `0xFEE`
  - Control bytes are read LSB-first (`1` = literal byte, `0` = 2-byte back-reference)
  - Back-reference encoding (`lo`, `hi`):
    - `offset = ((hi & 0xF0) << 4) | lo`
    - `count = 3 + (~hi & 0x0F)` (low nibble length field is bitwise-inverted)
- **Format**: Gray8 (8 bits per pixel, 1 byte per pixel)
- **Row order**: Top-down, tightly packed (stride = `width`)
- **Minimum decompressed size**: `width * height` bytes

## Decoding Notes

1. Read the `0x14`-byte header and verify the signature equals `b"AMAP"`.
2. Read `width` and `height` as unsigned 16-bit little-endian integers at offsets `0x04` and `0x06`.
3. Validate `width` and `height` against positive and maximum dimension/pixel limits.
4. Read `unpacked_size` as a signed 32-bit little-endian integer at offset `0x10`, validating that it is at least `width * height` and within allowed memory limits.
5. Decompress the LZSS stream starting at offset `0x14` using the inverted length nibble (`count = 3 + (~hi & 0x0F)`).
6. Verify at least `width * height` bytes were produced and return the first `width * height` bytes as top-down mode `"L"`.

## Limitations

- Encoding/writing is not implemented.
