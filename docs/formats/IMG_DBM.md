# IMG_DBM — SYSD Engine Bitmap Format

- **Tag**: `DBM`
- **Extensions**: `.dbm`
- **Category**: Image (24-bpp bottom-up BGR bitmap, raw or LZSS-compressed)
- **Reference**: [`ImageDBM.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/SysD/ImageDBM.cs)

## Overview

`DBM` is a 24-bit uncompressed or Okumura LZSS-compressed BGR bitmap format used
by the SYSD engine. A 24-byte header stores the signature, total file size, and
image dimensions. At offset `0x18`, a 9-byte payload header specifies whether
the pixel stream is LZSS-compressed along with the packed and unpacked sizes.

## Binary Layout

All multi-byte integer fields are **little-endian**.

### File Header (`0x18` bytes)

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | `uint32` | `signature` | One of `0x004D44` (`"DM\0\0"`), `0x014D44` (`"DM\x01\0"`), or `0x044D44` (`"DM\x04\0"`) |
| `0x04` | 4 | `uint32` | `file_size` | Must equal total stream length |
| `0x08` | 2 | bytes | `reserved_0` | Unused by decoder |
| `0x0A` | 2 | `uint16` | `width` | Image width in pixels |
| `0x0C` | 2 | `uint16` | `height` | Image height in pixels |
| `0x0E` | 10 | bytes | `reserved_1` | Unused by decoder |

### Payload Header (`0x09` bytes at offset `0x18`)

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x18` | 1 | `uint8` | `is_packed` | `0` = raw BGR24 pixels; non-zero = LZSS-compressed |
| `0x19` | 4 | `int32` | `raw_packed_size` | Payload block size including this 9-byte header (`packed_size = raw_packed_size - 9`) |
| `0x1D` | 4 | `uint32` | `unpacked_size` | Expected length of the uncompressed pixel buffer |
| `0x21` | variable | bytes | `payload` | Raw or LZSS-compressed bottom-up `BGR24` pixel stream |

## Validation Rules

1. Total stream length must be at least `0x18` (24) bytes for metadata, and at least `0x21` (33) bytes for decoding.
2. `signature` at offset `0x00` must be one of `0x004D44`, `0x014D44`, or `0x044D44`.
3. `file_size` at offset `0x04` must match the total stream length.
4. `width` and `height` must be positive and within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS`.
5. `unpacked_size` must be at least `width * height * 3` and at most `DEFAULT_MAX_DECOMPRESS_SIZE`.
6. When `is_packed` is non-zero, `packed_size` (`raw_packed_size - 9`) must be non-negative and fit within the stream starting at `0x21`, and the decompressed output must contain at least `width * height * 3` bytes.
7. When `is_packed` is zero, `unpacked_size` bytes must be available in the stream starting at `0x21`.

## Decoding

1. Validate the 24-byte header and read `width` and `height` (fixed `24` bpp).
2. Seek to offset `0x18` and read `is_packed`, `raw_packed_size`, and `unpacked_size`.
3. Obtain the pixel buffer:
   - If `is_packed != 0`: read `packed_size = raw_packed_size - 9` bytes and decompress using Okumura 1989 LZSS (`frame_size=0x1000`, `frame_init_pos=0xFEE`, `frame_fill=0`).
   - Otherwise: read `unpacked_size` raw bytes.
4. Convert the first `width * height * 3` bytes from `BGR24` to `RGB24`.
5. Flip rows from bottom-up order to top-down order and return a `DecodedImage` with mode `"RGB"`.

## Notes

- Writing (`DbmFormat.Write`) is not implemented in the reference decoder.
- No coordinate offset fields are stored in the format.
