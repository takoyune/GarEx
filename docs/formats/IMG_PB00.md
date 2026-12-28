# IMG_PB00 — Mixwill Soft Image Format

- **Tag**: `PB00`
- **Extensions**: `.pb`
- **Category**: Image (Planar PackBits-like RLE, 24-bit RGB / 32-bit RGBA)
- **Reference**: [`ImagePB00.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Mixwill/ImagePB00.cs)

## Overview

`PB00` is a planar RLE-compressed truecolor image format used by Mixwill soft.
A 32-byte header declares the channel count (3 for RGB24 or 4 for RGBA32),
image dimensions, and the compressed byte length of each channel plane.
Channel planes are stored sequentially in `R, G, B[, A]` order starting at
offset `0x20`.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"PB00"` (`0x30304250` LE) |
| `0x04` | 4 | `int32` | `channels` | Bytes per pixel (`3` = 24-bit, `4` = 32-bit); `BPP = channels * 8` |
| `0x08` | 4 | `uint32` | `width` | Image width in pixels |
| `0x0C` | 4 | `uint32` | `height` | Image height in pixels |
| `0x10` | 16 | `int32[4]` | `channel_table` | Compressed stream byte lengths for planes `0..3` |
| `0x20` | variable | bytes | `planes` | Concatenated RLE-compressed channel streams |

## Validation Rules

1. Total stream length must be at least `0x20` (32) bytes.
2. `signature` at offset `0x00` must equal `b"PB00"`.
3. `width` and `height` must be positive and within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS`.
4. `channels` must be `3` (24-bit RGB) or `4` (32-bit RGBA).
5. Each `channel_table[i]` for active channels (`0 <= i < channels`) must be non-negative, and the total compressed plane data must fit within the stream.
6. Each RLE opcode's operand bytes must lie within its plane stream, and decoded pixels must not overflow `width * height` for that channel.

## Decoding

1. Parse and validate the 32-byte header.
2. Allocate a top-down pixel buffer of size `width * height * channels` initialized to zeros.
3. For each channel plane `i` in `0 .. channels - 1`:
   - Read `length = channel_table[i]` bytes sequentially starting from `0x20`.
   - Decompress into interleaved channel offset `i` (plane order is `R, G, B, A`, corresponding to BGR(A) byte indices `{2, 1, 0, 3}` in the reference implementation) using signed-control-byte RLE:
     - Read signed byte `b` (`int8`, range `-128..127`).
     - If `b >= 0`: copy `count = b + 1` (`1..128`) literal bytes from the stream into consecutive pixels of this channel (`dst += channels`).
     - If `b < 0`: read one byte `c` and repeat it `count = 1 - b` (`2..129`) times into consecutive pixels of this channel (`dst += channels`).
4. Return a top-down `DecodedImage` with mode `"RGB"` (3 channels) or `"RGBA"` (4 channels).

## Notes

- Unlike standard PackBits, control byte `-128` is not a no-op; it repeats the following byte `1 - (-128) = 129` times.
- No coordinate offset fields are present in the format.
- Writing (`Pb00Format.Write`) is not implemented in the reference decoder.
