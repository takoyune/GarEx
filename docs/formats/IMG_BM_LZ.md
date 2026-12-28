# IMG_BM_LZ — LZ-Compressed Bitmap Format (`BM_` / `SZDD`)

- **Tag**: `BM_`
- **Extensions**: `.bm_`, `.gpp`, `.meh`, `.gr_`
- **Category**: Image (LZSS-compressed BMP)
- **Reference**: [`ImageLZ.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/ImageLZ.cs)

## Overview

`BM_` wraps a standard Windows/OS2 BMP image stream inside an `SZDD` LZSS container.
After the 14-byte header, the remainder of the stream is compressed using Okumura
LZSS with a 4096-byte sliding window pre-filled with `0x20` (ASCII space) and an
initial write position of `0x0FF0` (`0x1000 - 0x10`).

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"SZDD"` (`0x44445A53` LE) |
| `0x04` | 10 | bytes | `reserved` | Header metadata skipped by decoder (LZSS payload starts at `0x0E`) |
| `0x0E` | variable | bytes | `payload` | Okumura LZSS-compressed BMP file (`BM` header + DIB header + optional palette/masks + pixels) |

## LZSS Parameters

| Parameter | Value | Notes |
|-----------|-------|-------|
| `frame_size` | `0x1000` (4096) | Power-of-two ring buffer size |
| `frame_fill` | `0x20` | Initial byte value filling the ring buffer |
| `frame_init_pos` | `0x0FF0` (`0x1000 - 0x10`) | Initial ring buffer write position |

## Validation Rules

1. Total stream length must be at least `0x0E` (14) bytes.
2. `signature` at offset `0x00` must equal `b"SZDD"`.
3. A non-empty compressed payload must follow the 14-byte header.
4. Decompression must complete within `DEFAULT_MAX_DECOMPRESS_SIZE`.
5. The decompressed BMP stream must begin with `b"BM"`, contain a valid `BITMAPCOREHEADER` (12 bytes) or `BITMAPINFOHEADER`-compatible (`>= 40` bytes) DIB header, positive dimensions within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS`, a supported bit depth (`1`, `4`, `8`, `16`, `24`, or `32`), and supported compression (`BI_RGB` = `0`, or `BI_BITFIELDS` = `3` for 16/32 bpp).
6. Pixel offset and 4-byte-aligned row data must lie strictly within the decompressed BMP buffer.

## Decoding

1. Validate the `SZDD` signature and seek to offset `0x0E`.
2. Decompress the remaining bytes with bounded Okumura LZSS decompression (`frame_size=0x1000`, `frame_fill=0x20`, `frame_init_pos=0x0FF0`).
3. Parse the embedded BMP file header and DIB header to determine dimensions, bit depth, compression, row stride (`((width * bpp + 31) // 32) * 4`), palette/bitfield layout, and orientation (bottom-up when height > 0, top-down when height < 0).
4. Convert pixel data into a top-down `DecodedImage`:
   - `1`, `4`, `8` bpp: expand color table entries to `RGB`.
   - `16` bpp: convert `BGR565` (when green mask is `0x07E0`) or `BGR555` to `RGB`.
   - `24` bpp: strip row padding and convert `BGR` to `RGB`.
   - `32` bpp: strip row padding and convert `BGRA` to `RGBA` (forcing opaque alpha when all alpha bytes are `0` to handle `BGRX` bitmaps).
5. Flip rows to top-down order if the BMP is stored bottom-up.

## Notes

- Encoding/writing is not implemented in the reference implementation (`CanWrite = false`).
- No coordinate offset fields are present in the format.
