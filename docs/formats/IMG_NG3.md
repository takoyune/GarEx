# IMG_NG3 — BasiL Image Format

- **Tag**: `NG3`
- **Extensions**: `.ng3`
- **Category**: Image (24-bit BGR24, bottom-up, 256-entry BGR palette with opcode compression)
- **Reference**: [`ImageNG3.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Basil/ImageNG3.cs)

## Overview

`NG3` is a bitmap image format used by BasiL titles. It pairs a 256-entry
24-bit `BGR` palette with a byte-stream pixel payload supporting literal
24-bit pixels, single palette-indexed pixels, and palette-indexed runs.
Decoded scanlines are stored bottom-up in `BGR24` order.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | `0x0033474E` LE (ASCII `"NG3\0"`) |
| `0x04` | 4 | `uint32` | `width` | Image width in pixels |
| `0x08` | 4 | `uint32` | `height` | Image height in pixels |
| `0x0C` | 768 (`0x300`) | bytes | `palette` | 256 entries × 3 bytes (`B, G, R`) |
| `0x30C` | variable | bytes | `pixels` | Opcode-encoded bottom-up `BGR24` stream |

## Opcode Stream

The decoder maintains a zero-initialized output buffer of size
`stride * height` where `stride = width * 3`, and a write cursor `dst = 0`.
While `dst < len(pixels)`, it inspects the next byte `ctl` (without consuming
it first):

| `ctl` value | Consumed bytes | Layout | Action |
|-------------|----------------|--------|--------|
| EOF (`-1`) | 0 | — | Stop decoding cleanly; remaining pixels stay zero |
| `0x01` | 2 | `[0x01, idx]` | Emit 1 pixel from `palette[idx]` (`B, G, R`) |
| `0x02` | 3 | `[0x02, idx, count]` | Emit `count` copies of `palette[idx]` (`B, G, R`) |
| any other byte | 3 | `[B, G, R]` | Emit 1 literal `BGR24` pixel |

## Validation Rules

1. Total stream length must be at least `0x0C` (12) bytes.
2. `signature` at offset `0x00` must equal `b"NG3\x00"` (`0x0033474E` LE).
3. `width` and `height` must be positive and within `MAX_IMAGE_DIM` and
   `MAX_IMAGE_PIXELS`.
4. The palette starting at offset `0x0C` must contain a full 768 bytes
   (256 × 3).
5. Opcode operands and literal pixels must not be truncated mid-token:
   - `ctl == 1` requires at least 2 bytes remaining.
   - `ctl == 2` requires at least 3 bytes remaining.
   - Any other `ctl` requires at least 3 bytes remaining.
6. A `ctl == 2` run must not write past the end of the output buffer
   (`dst + count * 3 <= len(pixels)`).

## Decoding

1. Parse and validate the 12-byte header (`signature`, `width`, `height`).
2. Seek to `0x0C` and read the 768-byte `BGR` palette.
3. Allocate a zeroed `bytearray(width * height * 3)` output buffer.
4. Decode opcodes from offset `0x30C` until `dst == len(pixels)` or clean EOF.
5. Convert `BGR24` to `RGB24` (`bgr_to_rgb`) and flip rows vertically from
   bottom-up to top-down (`flip_rows`).
6. Return `DecodedImage(width=width, height=height, mode="RGB", pixels=rgb)`.

## Notes

- Bit depth is fixed at 24 bpp (`BGR24`); the format has no alpha channel or
  coordinate offset fields.
- Writing (`Ng3Format.Write`) is not implemented in the reference
  implementation.
