# DPNG — QLIE Tiled Image Format

## Overview

| Field | Value |
|---|---|
| **Tag** | `DPNG` |
| **Description** | QLIE tiled image format |
| **Extensions** | `.png` |
| **Kind** | Image |
| **Signature (LE u32)** | `0x474E5044` (`44 50 4E 47` / `"DPNG"`) |
| **Upstream Reference** | https://github.com/morkt/GARbro/blob/master/ArcFormats/Qlie/ImageDPNG.cs |

## Format Description

DPNG is a tiled container format used by the QLIE visual novel engine. It stores a canvas dimension header followed by a sequence of rectangular tile entries, each optionally containing an embedded PNG image that is blitted onto a 32-bit RGBA canvas.

### File Header (`0x14` bytes)

| Offset | Type | Field | Description |
|---|---|---|---|
| `0x00` | `u32` (LE) | `signature` | Magic bytes `"DPNG"` (`0x474E5044`) |
| `0x04` | `4 bytes` | `reserved` | Skipped / unused by decoder |
| `0x08` | `i32` (LE) | `tile_count` | Number of tile entries (must be `> 0`) |
| `0x0C` | `u32` (LE) | `width` | Canvas width in pixels |
| `0x10` | `u32` (LE) | `height` | Canvas height in pixels |

The output pixel format is always 32 bpp (`RGBA`, initialized to transparent zero bytes).

### Tile Entry (`0x1C` bytes + payload)

Tile entries begin at offset `0x14` and appear sequentially for `tile_count` entries:

| Relative Offset | Type | Field | Description |
|---|---|---|---|
| `+0x00` | `i32` (LE) | `x` | Destination X coordinate on canvas |
| `+0x04` | `i32` (LE) | `y` | Destination Y coordinate on canvas |
| `+0x08` | `i32` (LE) | `tile_width` | Recorded tile width (unused; decoded PNG width is used) |
| `+0x0C` | `i32` (LE) | `tile_height` | Recorded tile height (unused; decoded PNG height is used) |
| `+0x10` | `u32` (LE) | `size` | Byte length of the embedded PNG payload |
| `+0x14` | `8 bytes` | `reserved` | Skipped / unused by decoder |
| `+0x1C` | `size bytes` | `png_data` | Embedded PNG image stream (skipped if `size == 0`) |

The next tile entry begins immediately after `png_data` at `tile_start + 0x1C + size`.

## Decoding Algorithm

1. Verify that the stream contains at least 20 bytes (`0x14`) and that bytes `0x00..0x03` equal ASCII `"DPNG"`.
2. Read `tile_count` (`i32` LE) at offset `0x08`, `width` (`u32` LE) at `0x0C`, and `height` (`u32` LE) at `0x10`.
   - Reject `tile_count <= 0`.
   - Validate `width` and `height` via `validate_image_dimensions`.
3. Allocate a zero-initialized `RGBA` canvas buffer of size `width * height * 4` bytes.
4. Starting at `next_tile = 0x14`, iterate `tile_count` times:
   - Seek to `next_tile` and read `x`, `y`, `tile_width`, `tile_height`, `size`, skipping the 8 trailing header bytes.
   - Compute `data_offset = next_tile + 0x1C` and `next_tile = data_offset + size`.
   - If `size == 0`, skip to the next tile entry.
   - Read `size` bytes of embedded PNG data and validate the 8-byte PNG signature (`89 50 4E 47 0D 0A 1A 0A`).
   - Decode the embedded PNG into a `DecodedImage` and convert `"RGB"` or `"L"` modes to opaque `"RGBA"` as needed.
   - Verify the tile rectangle `(x, y, tile.width, tile.height)` fits strictly within `(0, 0, width, height)`.
   - Overwrite the destination rectangle on the canvas row by row (direct copy without alpha blending, matching the reference behavior).
5. Return a top-down row-major `DecodedImage` with `mode="RGBA"`.

## Writing

Encoding/writing DPNG files is not implemented in the reference format.

## Security & Validation Notes

- Header size, signature, `tile_count > 0`, and canvas dimensions/pixel count are validated before allocating the canvas buffer.
- Each tile header and payload offset is bounds-checked against the stream length to prevent truncated or out-of-range reads.
- `tile_count` is checked against the minimum possible byte size (`0x14 + tile_count * 0x1C`) to prevent excessive loop iterations on malformed files.
- Embedded tile PNG payloads are validated for the PNG signature, chunk bounds, CRCs, dimensions, and bounded zlib decompression.
- Tile destination coordinates and decoded dimensions are verified to stay within the canvas bounds before blitting.
- Pure Python stdlib only; zero external dependencies.
