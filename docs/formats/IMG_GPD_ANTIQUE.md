# GPD (An*tique) Image Format (`GPD/ANTIQUE`)

## Reference

- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Antique/ImageGPD.cs

## Overview

`GPD/ANTIQUE` is an image format used by An*tique titles. It stores 8-bit indexed (`BGRX` palette), 24-bit `BGR24`, or 32-bit `BGR32` (opaque `BGRX`) pixel data in bottom-up row order, either uncompressed or compressed with Okumura 1989 LZSS.

- **Tag**: `GPD/ANTIQUE`
- **Extensions**: `.gpd`
- **Signature**: `0x20445047` little-endian (`b"GPD "`)

## Header Layout (`0x18` bytes)

| Offset | Size | Type | Description |
|--------|------|------|-------------|
| `0x00` | 4 | `uint32` LE | Signature: `0x20445047` (`b"GPD "`) |
| `0x04` | 4 | bytes | Reserved / unused by decoder |
| `0x08` | 4 | `uint32` LE | Image width in pixels |
| `0x0C` | 4 | `uint32` LE | Image height in pixels |
| `0x10` | 4 | `int32` LE | Palette color count (used when `bpp == 8`) |
| `0x14` | 4 | `int32` LE | Bits per pixel (`8`, `24`, or `32`) |

## Palette (8-bit only)

When `bpp == 8`, a palette immediately follows the header at offset `0x18`:

- Entry count: `colors` (`1 <= colors <= 256`)
- Entry format: 4 bytes per entry (`B`, `G`, `R`, `X`), where `X` is ignored/padding.

## Pixel Payload

Immediately following the header (or palette for 8-bit images):

| Offset | Size | Type | Description |
|--------|------|------|-------------|
| `0x00` | 4 | `int32` LE | `packed_size`: `-1` for raw uncompressed pixels; non-negative for LZSS-compressed stream |
| `0x04` | variable | bytes | Pixel payload |

- `stride = width * (bpp // 8)`
- `unpacked_size = stride * height`
- When `packed_size == -1`, the next `unpacked_size` bytes are copied verbatim.
- Otherwise, the payload is decompressed using Okumura 1989 LZSS (`frame_size=0x1000`, `frame_init_pos=0xFEE`, `frame_fill=0x00`) to `unpacked_size` bytes.

## Row Order & Pixel Conversion

Rows are stored **bottom-up** and flipped to top-down order:

- `8 bpp` (`Indexed8` + `BGRX` palette) -> `RGB` (24-bit)
- `24 bpp` (`BGR24`) -> `RGB` (24-bit)
- `32 bpp` (`BGR32` / `BGRX`) -> `RGBA` (32-bit, alpha forced to `0xFF`)
