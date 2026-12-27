# IMG_BMZ — BlackRainbow Compressed Bitmap Format

- **Tag**: `BMZ`
- **Extensions**: `.bmz`
- **Category**: Image (zlib-compressed BMP)
- **Reference**: [`ImageBMZ.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/BlackRainbow/ImageBMZ.cs)

## Overview

`BMZ` is a lightweight wrapper around a standard Windows/OS2 BMP image stream,
compressed with zlib. An 8-byte header carries the `ZLC3` magic signature and
the uncompressed BMP length, immediately followed by the zlib-compressed BMP payload.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"ZLC3"` (`0x33434C5A` LE) |
| `0x04` | 4 | `uint32` | `uncompressed_size` | Expected byte length of the decompressed BMP stream |
| `0x08` | variable | bytes | `payload` | Zlib-compressed BMP file (`BM` header + DIB header + optional palette/masks + pixels) |

## Validation Rules

1. Total stream length must be at least `0x08` (8) bytes.
2. `signature` at offset `0x00` must equal `b"ZLC3"`.
3. `uncompressed_size` must be between `26` (minimum `BITMAPCOREHEADER` BMP size) and `DEFAULT_MAX_DECOMPRESS_SIZE`.
4. The zlib payload must decompress cleanly without exceeding `uncompressed_size`, and the decompressed length must match `uncompressed_size`.
5. The embedded BMP stream must begin with `b"BM"`, contain a valid `BITMAPCOREHEADER` (12 bytes) or `BITMAPINFOHEADER`-compatible (`>= 40` bytes) DIB header, positive dimensions within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS`, a supported bit depth (`1`, `4`, `8`, `16`, `24`, or `32`), and supported compression (`BI_RGB` = `0`, or `BI_BITFIELDS` = `3` for 16/32 bpp).
6. Pixel offset and 4-byte-aligned row data must lie strictly within the decompressed BMP buffer.

## Decoding

1. Validate the 8-byte `ZLC3` header and decompress the remainder with bounded zlib decompression (`safe_zlib_decompress`).
2. Parse the embedded BMP file header and DIB header to determine dimensions, bit depth, compression, row stride (`((width * bpp + 31) // 32) * 4`), palette/bitfield layout, and orientation (bottom-up when height > 0, top-down when height < 0).
3. Convert pixel data into a top-down `DecodedImage`:
   - `1`, `4`, `8` bpp: expand color table entries to `RGB`.
   - `16` bpp: convert `BGR565` (when green mask is `0x07E0`) or `BGR555` to `RGB`.
   - `24` bpp: strip row padding and convert `BGR` to `RGB`.
   - `32` bpp: strip row padding and convert `BGRA` to `RGBA` (forcing opaque alpha when all alpha bytes are `0` to handle `BGRX` bitmaps).
4. Flip rows to top-down order if the BMP is stored bottom-up.

## Notes

- Writing (`BmzFormat.Write` in the reference implementation) wraps a standard BMP stream with `ZLC3`, the uncompressed BMP length, and level-9 zlib compression.
- No coordinate offset fields are present in the format.
