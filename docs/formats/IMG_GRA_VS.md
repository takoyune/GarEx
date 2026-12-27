# IMG_GRA_VS — Virgin Snow (Kurumi) Image Format

- **Tag**: `GRA/VS`
- **Extensions**: `.gra`
- **Category**: Image (XOR-obfuscated, zlib-compressed Windows BMP)
- **Reference**: [`ImageGRA.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Kurumi/ImageGRA.cs)

## Overview

`GRA/VS` is an image format used by Kurumi's *Virgin Snow* engine. A 32-byte (`0x20`)
ASCII header is followed by a zlib-compressed Windows BMP stream obfuscated with a
2-byte alternating XOR key.

## Binary Layout

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 31 | ASCII | `signature` | `"Virgin Snow Compressed Data 1.0"` |
| `0x1F` | 1 | `uint8` | `padding` | Usually `0x00` (ignored by prefix check) |
| `0x20` | EOF | bytes | `payload` | XOR-obfuscated zlib stream containing a standard BMP |

## Decryption & Decompression

1. Seek to offset `0x20`.
2. Decrypt each remaining byte `payload[i]` using the 2-byte repeating XOR key
   `[0x5A, 0xA5]`:
   - `decrypted[i] = payload[i] ^ key[(0x20 + i) % 2]`
   - Since `0x20` is even, even-indexed payload bytes are XORed with `0x5A` and
     odd-indexed payload bytes are XORed with `0xA5`.
3. Decompress the resulting stream using standard zlib (`deflate` with zlib header)
   with a strict upper output size bound (`DEFAULT_MAX_DECOMPRESS_SIZE`).

## Embedded BMP Decoding

The decompressed payload is a standard Windows BMP (`"BM"` signature):

- **Header**: Supports `BITMAPCOREHEADER` (12 bytes) and `BITMAPINFOHEADER`+ (≥ 40 bytes).
- **Dimensions**: Negative height in `BITMAPINFOHEADER` indicates top-down row order;
  positive height indicates bottom-up row order (rows are flipped to top-down).
- **Validation**: Dimensions are checked against `MAX_IMAGE_DIM` and `MAX_IMAGE_PIXELS`.
- **Pixel formats** (`BI_RGB` / uncompressed):
  - **8-bit paletted**: BGRA palette (or BGR palette for `BITMAPCOREHEADER`) expanded to `RGB`.
  - **16-bit BGR555**: Expanded to `RGB` (24-bit).
  - **24-bit BGR**: Channel-swapped to `RGB` (24-bit).
  - **32-bit BGRA**: Channel-swapped to `RGBA` (32-bit, alpha preserved).

Row strides in the BMP pixel array are padded to 4-byte boundaries (`(width * bytes_per_pixel + 3) & ~3`).

## Notes

- Encoding / writing (`GraFormat.Write`) is not implemented in the reference decoder.
- Unsupported BMP compressions (e.g. RLE or bitfields) raise `CorruptArchiveError`.
