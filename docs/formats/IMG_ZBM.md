# IMG_ZBM — Crowd LZ-Compressed Bitmap Format (`ZBM`)

- **Tag**: `ZBM`
- **Extensions**: `.zbm`
- **Category**: Image (LZSS-compressed XOR-obfuscated BMP)
- **Reference**: [`ImageZBM.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Crowd/ImageZBM.cs)

## Overview

`ZBM` is Crowd's LZ-compressed bitmap format. It wraps a standard Windows/OS2
BMP image inside an `SZDD` LZSS container with a 14-byte header, and obfuscates
the beginning of the decompressed BMP stream by XORing the leading bytes with
`0xFF`.

## Binary Layout

All multi-byte integer fields are **little-endian**.

| Offset | Size | Type | Field | Notes |
|--------|------|------|-------|-------|
| `0x00` | 4 | bytes | `signature` | ASCII `"SZDD"` (`0x44445A53` LE) |
| `0x04` | 6 | bytes | `reserved` | Header metadata skipped by decoder |
| `0x0A` | 4 | int32 | `data_length` | Uncompressed BMP payload length in bytes |
| `0x0E` | variable | bytes | `payload` | Okumura LZSS-compressed BMP stream |

## LZSS Parameters

| Parameter | Value | Notes |
|-----------|-------|-------|
| `frame_size` | `0x1000` (4096) | Power-of-two ring buffer size |
| `frame_fill` | `0x20` | Initial byte value filling the ring buffer |
| `frame_init_pos` | `0x0FF0` (`0x1000 - 0x10`) | Initial ring buffer write position |

## Obfuscation

- **`ReadMetaData`**: Decompresses up to `54` output bytes from up to `100` input bytes starting at offset `0x0E`, then XORs all `54` bytes with `0xFF`.
- **`Read`**: Decompresses `data_length` bytes starting at offset `0x0E`, then XORs the first `min(100, len(data))` bytes with `0xFF`.

## Validation Rules

1. Total stream length must be at least `0x0E` (14) bytes.
2. `signature` at offset `0x00` must equal `b"SZDD"`.
3. `data_length` at offset `0x0A` must be positive and within `DEFAULT_MAX_DECOMPRESS_SIZE` when decoding.
4. A non-empty compressed payload must follow the 14-byte header.
5. After XORing with `0xFF`, the decompressed stream must begin with `b"BM"`, contain a valid `BITMAPCOREHEADER` (12 bytes) or `BITMAPINFOHEADER`-compatible (`>= 40` bytes) DIB header, positive dimensions within `MAX_IMAGE_DIM` / `MAX_IMAGE_PIXELS`, a supported bit depth (`1`, `4`, `8`, `16`, `24`, or `32`), and supported compression (`BI_RGB` = `0`, or `BI_BITFIELDS` = `3` for 16/32 bpp).
6. For full decoding, pixel offset and 4-byte-aligned row data must lie strictly within the decompressed BMP buffer.

## Decoding

1. Validate the 14-byte `SZDD` header and read `data_length` (LE `int32` at `0x0A`).
2. Decompress the remaining stream from offset `0x0E` using bounded Okumura LZSS (`frame_size=0x1000`, `frame_fill=0x20`, `frame_init_pos=0x0FF0`, `uncompressed_size=data_length`).
3. XOR the first `min(100, len(data))` decompressed bytes with `0xFF`.
4. Parse and decode the resulting BMP payload into a top-down `DecodedImage`.

## Notes

- Encoding/writing is not implemented in the reference implementation (`CanWrite = false`).
- `ZBM` shares the `b"SZDD"` container signature with `BM_`; probing distinguishes `ZBM` by checking that the first two decompressed bytes XOR `0xFF` equal `b"BM"`.
