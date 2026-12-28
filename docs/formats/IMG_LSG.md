# LSG — Kogado / Hypatia Image Format

- **Tag**: `LSG`
- **Extensions**: `lsg`
- **Type**: Uncompressed raster image (8-bit indexed/grayscale or 24-bit BGR, top-down)
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Hypatia/ImageLSG.cs>

## Header Layout

A `0x14` (20) byte header is stored at the start of the stream, little-endian:

| Offset | Size | Type | Description |
|--------|------|------|-------------|
| `0x00` | 4 | `uint32` | Magic signature `0x00004D42` (`b"BM\x00\x00"`) |
| `0x04` | 4 | `int32` | Bitmap payload size in bytes (`BitmapSize`) |
| `0x08` | 4 | `int32` | Bits per pixel (`8` or `24`) |
| `0x0C` | 4 | `uint32` | Image width in pixels |
| `0x10` | 4 | `uint32` | Image height in pixels |

## Pixel Data

- **Offset**: `0x14` (20), immediately following the header
- **Length**: `BitmapSize` bytes (must be at least `width * height * (bpp // 8)`)
- **Compression**: None (raw uncompressed pixels)
- **Row order**: Top-down, tightly packed
- **Pixel formats**:
  - `bpp == 8`: 8-bit indexed (`Indexed8`) if a sidecar palette is found, otherwise 8-bit grayscale (`Gray8` / mode `"L"`).
  - `bpp == 24`: 24-bit `Bgr24`, converted to mode `"RGB"` by swapping red and blue channels.

## Sidecar Palette Lookup (8-bit only)

When decoding an 8-bit LSG file from disk, an external 256-entry RGB palette (`0x100 * 3 = 768` bytes) is checked in order:

1. Same directory and stem with extension `.pal` (`<stem>.pal`)
2. Same directory named `base.pal`

If neither file exists (or when decoding from an in-memory buffer with no file path), pixel indices are returned directly as 8-bit grayscale (`"L"`).

## Decoding Notes

1. Read the `0x14`-byte header and verify the signature equals `b"BM\x00\x00"` (`0x00004D42` LE).
2. Verify `bpp` is `8` or `24` and validate `width` and `height` against positive and maximum dimension/pixel limits.
3. Verify `BitmapSize >= width * height * (bpp // 8)` and that at least `BitmapSize` bytes remain after offset `0x14`.
4. Read `BitmapSize` bytes starting at `0x14` and slice the leading `width * height * (bpp // 8)` bytes.
5. For 8-bit images, apply the sidecar RGB palette to produce `"RGB"` when present, or return `"L"`.
6. For 24-bit images, convert `BGR24` to `"RGB"`.

## Limitations

- Encoding/writing is not implemented.
