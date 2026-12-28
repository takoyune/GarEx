# TX — Digital Works Texture Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `TX` |
| Engine | Digital Works |
| Extensions | `.tmx`, `.tx` |
| Signature | `0x00035854` / `0x00025854` (`"TX"` ASCII at offset `0x00`) |
| Bits per Pixel | 8 (Indexed8 with BGRA palette), 24 (BGR24), 32 (BGRA32); header allows 1–4 bytes/pixel |
| Row Order | Top-down, organized in `256 × 256` pixel blocks |
| Compression | None (uncompressed block-tiled raw pixels) |
| Reference | [ImageTX.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/DigitalWorks/ImageTX.cs) |

## File Layout

All multi-byte integers are little-endian.

### Header (`0x10` bytes)

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 2 | `char[2]` | Magic signature: `b"TX"`. |
| `0x02` | 2 | `uint16` | Width in 256-pixel blocks (`width = w_blocks * 256`). |
| `0x04` | 2 | `uint16` | Height in 256-pixel blocks (`height = h_blocks * 256`). |
| `0x06` | 1 | `uint8` | Bytes per pixel (`1` = 8 bpp, `2` = 16 bpp, `3` = 24 bpp, `4` = 32 bpp). |
| `0x07` | 9 | `uint8[9]` | Unused/reserved header bytes. |

### Pixel Data (starting at `0x10`)

The image is divided into `x_blocks = width / 256` columns and `y_blocks = height / 256` rows of `256 × 256` pixel blocks stored in row-major block order. Within each block, scanlines are stored top-down in contiguous chunks of `block_stride = 256 * bytes_per_pixel` bytes.

Total pixel data size is `width * height * bytes_per_pixel` bytes.

### Palette (8 bpp only, immediately after pixel data)

When `bytes_per_pixel == 1` (8 bpp), a 256-entry (`0x100 × 4 = 1024` bytes) palette in `BGRA` byte order immediately follows the pixel data.

## Decoding Procedure

1. Verify the stream is at least `0x10` (16) bytes long and begins with `b"TX"`.
2. Read `w_blocks` (`uint16` at `0x02`), `h_blocks` (`uint16` at `0x04`), and `bytes_per_pixel` (`uint8` at `0x06`).
3. Validate `1 <= bytes_per_pixel <= 4`, and compute `width = w_blocks * 256`, `height = h_blocks * 256`, and `bpp = bytes_per_pixel * 8`.
4. Validate `width` and `height` are positive and within safe decoder limits.
5. Starting at offset `0x10`, read blocks row-by-row (`y_blocks` rows, `x_blocks` columns per row). For each block, read `256` scanlines of `block_stride = 256 * bytes_per_pixel` bytes into the destination image buffer at row stride `width * bytes_per_pixel`.
6. Convert to standard top-down RGB/RGBA output:
   - `8` bpp: read `1024` bytes of `BGRA` palette and expand indices to `RGBA`.
   - `24` bpp: convert `BGR24` to `RGB24`.
   - `32` bpp: convert `BGRA32` to `RGBA32` preserving alpha.

## Validation Notes

- Truncated headers, mismatched magic signatures, invalid `bytes_per_pixel` values (outside `1..4`), or zero/oversized dimensions raise `CorruptArchiveError`.
- Truncated pixel data or missing/truncated 8 bpp palette data raise `CorruptArchiveError`.
- While the reference header accepts `bytes_per_pixel == 2` (16 bpp), its pixel path only maps `8` (`Indexed8`), `24` (`Bgr24`), and falls through to `Bgra32` for other values without resizing the stride; this decoder rejects `16` bpp during `decode()` with `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
