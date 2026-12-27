# CGD/CARRIERE — Carriere Image Format

- **Tag**: `CGD/CARRIERE`
- **Extensions**: `cgd`
- **Type**: Uncompressed raster image (BGRA32, top-down)
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Carriere/ImageCGD.cs>

## Header Layout

Total header size is `0x14` (20) bytes, little-endian:

| Offset | Size | Type | Description |
|--------|------|------|-------------|
| `0x00` | 4 | `bytes` / `uint32` | Magic signature `0x00646763` (`b"cgd\x00"`) |
| `0x04` | 8 | `bytes` | Reserved / unused by decoder |
| `0x0C` | 4 | `uint32` | Image width in pixels |
| `0x10` | 4 | `uint32` | Image height in pixels |

## Pixel Data

Pixel data begins immediately after the header at offset `0x14` (20):

- **Encoding**: Uncompressed raw pixels
- **Format**: BGRA32 (4 bytes per pixel: Blue, Green, Red, Alpha)
- **Row order**: Top-down, tightly packed (stride = `width * 4`)
- **Size**: `width * height * 4` bytes

## Decoding Notes

1. Read the 20-byte header and verify the signature matches `b"cgd\x00"`.
2. Read `width` and `height` as unsigned 32-bit little-endian integers at offsets `0x0C` and `0x10`.
3. Validate `width` and `height` against positive and maximum dimension/pixel limits.
4. Read `width * height * 4` bytes starting at offset `0x14` and verify the stream is not truncated.
5. Swizzle BGRA32 to RGBA32 while preserving the alpha channel.

## Limitations

- Encoding/writing is not implemented.
