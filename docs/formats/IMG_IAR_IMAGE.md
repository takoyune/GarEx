# IAR/IMAGE — SAS5 Engine Image Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `IAR/IMAGE` |
| Engine | SAS5 |
| Extensions | *(none — internal GARbro intermediate format)* |
| Signature | `0x00524149` (`b"IAR\x00"` followed by `b"SAS5"`) |
| Bits per Pixel | 32 (BGRA32), 24 (BGR24), 8 (Gray8 or Indexed8) |
| Row Order | Top-down |
| Compression | None (uncompressed intermediate pixel buffer) |
| Reference | [ImageIAR.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Sas5/ImageIAR.cs) |

## File Layout

`IAR/IMAGE` is an artificial intermediate container format used to represent extracted entries from SAS5 IAR archives. All multi-byte integers are little-endian.

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | Magic signature: `b"IAR\x00"` (`0x00524149`). |
| `0x04` | 4 | `char[4]` | Engine tag: `b"SAS5"`. |
| `0x08` | 4 | `uint32` | Image width in pixels. |
| `0x0C` | 4 | `uint32` | Image height in pixels. |
| `0x10` | 4 | `int32` | Negated X offset (`meta.offset_x = -raw_offset_x`). |
| `0x14` | 4 | `int32` | Negated Y offset (`meta.offset_y = -raw_offset_y`). |
| `0x18` | 4 | `int32` | Bits per pixel (`32`, `24`, or `8`). |
| `0x1C` | 4 | `int32` | Row stride in bytes. |
| `0x20` | 4 | `int32` | Palette byte length (`0` if unpaletted). |
| `0x24` | 4 | `int32` | Pixel buffer byte length. |
| `0x28` | `PaletteSize` | `uint8[]` | Optional BGR/BGRX palette data (present when `PaletteSize > 0`). |
| `0x28 + PaletteSize` | `ImageSize` | `uint8[]` | Top-down pixel buffer laid out at `Stride` bytes per row. |

## Decoding Procedure

1. Verify the stream is at least `0x28` (40) bytes long.
2. Verify bytes `0x00..0x04` equal `b"IAR\x00"` and bytes `0x04..0x08` equal `b"SAS5"`.
3. Parse `width`, `height`, `offset_x`, `offset_y`, `bpp`, `stride`, `palette_size`, and `image_size` from offsets `0x08..0x28`. Negate `offset_x` and `offset_y`.
4. Validate dimensions against safe limits, verify `bpp` is one of `32`, `24`, or `8`, and ensure `palette_size >= 0`, `image_size >= 0`, and `stride >= width * channels`.
5. If `palette_size > 0`, read `palette_size` bytes from offset `0x28`. For indexed 8-bit images, compute `color_size = min(0x400, palette_size) // 0x100` (must be `>= 3`) and read 256 RGB entries in `B, G, R` byte order at spacing `color_size`.
6. Read `image_size` bytes of pixel data starting at `0x28 + palette_size`.
7. Extract rows of `width * channels` bytes at `stride` intervals and convert to output mode:
   - `32` bpp: `BGRA` → `RGBA`
   - `24` bpp: `BGR` → `RGB`
   - `8` bpp with `palette_size == 0`: `L` (Gray8)
   - `8` bpp with `palette_size > 0`: expand indices via the 256-entry palette → `RGB`

## Validation Notes

- Files with a mismatched `IAR\x00` or `SAS5` signature are rejected.
- Invalid dimensions, negative sizes, unsupported BPP values, insufficient stride, or truncated header/palette/pixel payloads raise `CorruptArchiveError`.
- For indexed images, `palette_size` values that yield fewer than 3 bytes per entry (`color_size < 3`) are rejected.
- Write support is not implemented in the reference format handler.
