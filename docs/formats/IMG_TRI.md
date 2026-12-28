# IMG_TRI — Triangle Image Format

- **Tag**: `TRI`
- **Extensions**: `.tri`
- **Category**: Image (LZ/XOR-compressed BMP)
- **Reference**: [`ImageTRI.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Triangle/ImageTRI.cs)

## Overview

`TRI` wraps a standard Windows/OS2 BMP image stream in a custom LZ-style
compression format with a rolling XOR key on literal bytes. An 8-byte header
holds the `TRIz` signature and the XOR-obfuscated unpacked BMP size,
immediately followed by the compressed stream starting at offset `0x08`.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"TRIz"` (`0x7A495254` LE) |
| `0x04` | 4 | `uint32` | `unpacked_size_xor` | `unpacked_size = value ^ 0x65641538` |
| `0x08` | variable | bytes | `payload` | Compressed BMP bitstream |

## Compression Algorithm (`Unpack`)

State initialization:

- `dst = 0`
- `key = 0x7F`
- `prev_key = 0`
- `ctl = 0` (`uint32`)

Loop while `dst < output_length`:

1. Extract the next control bit (MSB-first):
   - `bit = ctl & 0x80000000`
   - `ctl = (ctl << 1) & 0xFFFFFFFF`
   - If `ctl == 0`, read a new little-endian `uint32` into `ctl`, then recompute `bit = ctl & 0x80000000` and `ctl = (ctl << 1) & 0xFFFFFFFF`.
2. **Literal** (`bit == 0`):
   - `prev_key = key`
   - Read one byte `b`; update `key = key ^ b`
   - Write `output[dst] = key`, `dst += 1`
3. **Back-reference** (`bit != 0`):
   - Read a little-endian `uint16` `offset`
   - `offset = (offset + ctl) & 0xFFFFFFFF`
   - `count = (offset >> 12) & 0x0F`
   - If `count == 0`:
     - Read one byte `extra`
     - `count = (prev_key + extra) & 0xFF`
     - If `count == 0`, stop decompression (end-of-stream marker)
     - `count += 15`
   - `count = min(count + 2, output_length - dst)`
   - Source offset: `src = dst + ~(offset & 0x0FFF)` (equivalently `dst - (offset & 0x0FFF) - 1`)
   - Copy `count` bytes from `src` to `dst` byte-by-byte (overlapping copy allowed).

## Validation Rules

1. Total stream length must be at least `8` bytes.
2. `signature` at offset `0x00` must equal `b"TRIz"`.
3. `unpacked_size` (`uint32 ^ 0x65641538`) must be between `26` (minimum `BITMAPCOREHEADER` BMP size) and `DEFAULT_MAX_DECOMPRESS_SIZE`.
4. Compressed reads must not truncate before output completes or an explicit end-of-stream marker is reached.
5. LZ back-references must satisfy `0 <= src < dst`.
6. The unpacked stream must begin with `b"BM"`, contain a valid `BITMAPCOREHEADER` (12 bytes) or `BITMAPINFOHEADER`-compatible (`>= 40` bytes) DIB header, positive dimensions within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS`, a supported bit depth (`1`, `4`, `8`, `16`, `24`, or `32`), supported compression (`BI_RGB` = `0`, or `BI_BITFIELDS` = `3` for 16/32 bpp), and pixel data bounds strictly within `unpacked_size`.

## Decoding

- `read_meta` unpacks up to `56` bytes (`min(unpacked_size, 56)`) and parses the BMP header to report `width`, `height`, `bpp`, and `format = "TRI"`.
- `decode` unpacks `unpacked_size` bytes and decodes the embedded BMP into a top-down `DecodedImage`:
  - `1`, `4`, `8` bpp: palette expansion to `RGB`.
  - `16` bpp: `BGR565` (when green mask is `0x07E0`) or `BGR555` to `RGB`.
  - `24` bpp: row-padding strip and `BGR` to `RGB`.
  - `32` bpp: row-padding strip and `BGRA` to `RGBA` (forcing opaque alpha when all alpha bytes are `0`).
- Bottom-up BMP rows are flipped to top-down order.

## Notes

- Writing (`TriFormat.Write`) is not implemented in the reference format.
- No coordinate offset fields are stored in the header.
