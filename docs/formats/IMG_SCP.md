# IMG_SCP — Scoop Compressed Bitmap Format

- **Tag**: `SCP`
- **Extensions**: *(none; signature-detected)*
- **Category**: Image (LZSS-compressed BMP)
- **Reference**: [`ImageSCP.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Scoop/ImageSCP.cs)

## Overview

`SCP` is a Scoop container wrapping a standard Windows/OS2 BMP image stream
compressed with a custom LZSS variant. An 8-byte header carries the `SCPz`
magic signature and an XOR-obfuscated uncompressed BMP length, immediately
followed by the compressed bitstream.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"SCPz"` (`0x7A504353` LE) |
| `0x04` | 4 | `uint32` | `encoded_length` | Uncompressed BMP byte length XORed with `0x65641538` |
| `0x08` | variable | bytes | `payload` | Custom LZSS bitstream encoding the BMP file |

## Compression Algorithm

The payload is decoded into an output buffer initialized with zeros using the
following state:

- `bits`: 32-bit unsigned control register, initialized to `0`.
- `dst`: output write index, initialized to `0`.
- `v`: running XOR literal byte, initialized to `0x7F`.
- `x`: previous literal byte (used for extended match counts), initialized to `0`.

Loop while `dst < output_length`:

1. Extract `ctl = bits >> 31`, then shift `bits = (bits << 1) & 0xFFFFFFFF`.
2. If `bits == 0`, read the next `uint32` LE into `bits` and `continue` (the lowest set bit of each 32-bit control word acts as an end-of-word sentinel).
3. If `ctl == 0` (**literal**):
   - `x = v`
   - `v = (v ^ read_u8()) & 0xFF`
   - `output[dst] = v; dst += 1`
4. If `ctl == 1` (**back-reference**):
   - `z = (read_u16() + (bits & 0xFFFF)) & 0xFFFF`
   - `count = (z >> 12) & 0x0F`
   - If `count == 0`:
     - `count = (x + read_u8()) & 0xFF`
     - If `count == 0`, stop decompression (`break`).
     - `count += 15`
   - `offset = ~(z & 0xFFF)` (relative byte offset in `[-4096, -1]`).
   - Copy `min(count + 2, output_length - dst)` bytes from `dst + offset` to `dst` in forward byte order (supporting overlapping copies).
   - `dst += copied`.

## Validation Rules

1. Total stream length must be at least `0x08` (8) bytes.
2. `signature` at offset `0x00` must equal `b"SCPz"`.
3. `uncompressed_size = encoded_length ^ 0x65641538` must be between `26` (minimum `BITMAPCOREHEADER` BMP size) and `DEFAULT_MAX_DECOMPRESS_SIZE`.
4. Back-reference source offset `dst + offset` must be non-negative (`>= 0`).
5. The decompressed BMP stream must begin with `b"BM"`, contain a valid `BITMAPCOREHEADER` (12 bytes) or `BITMAPINFOHEADER`-compatible (`>= 40` bytes) DIB header, positive dimensions within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS`, a supported bit depth (`1`, `4`, `8`, `16`, `24`, or `32`), and supported compression (`BI_RGB` = `0`, or `BI_BITFIELDS` = `3` for 16/32 bpp).
6. Pixel offset and 4-byte-aligned row data must lie strictly within the declared `uncompressed_size`.

## Decoding

1. Validate the 8-byte `SCPz` header and compute `uncompressed_size`.
2. For `read_meta()`, unpack the first `0x36` (54) bytes (or `uncompressed_size` if smaller) and validate the BMP header and bounds against `uncompressed_size`.
3. For `decode()`, unpack the full `uncompressed_size` bytes, parse the BMP header, and convert pixel data into a top-down `DecodedImage`:
   - `1`, `4`, `8` bpp: expand color table entries to `RGB`.
   - `16` bpp: convert `BGR565` (when green mask is `0x07E0`) or `BGR555` to `RGB`.
   - `24` bpp: strip row padding and convert `BGR` to `RGB`.
   - `32` bpp: strip row padding and convert `BGRA` to `RGBA` (forcing opaque alpha when all alpha bytes are `0` to handle `BGRX` bitmaps).
4. Flip rows to top-down order if the BMP is stored bottom-up.

## Notes

- Writing (`ScpFormat.Write`) is not implemented in the reference decoder.
- No coordinate offset fields are present in the format.
