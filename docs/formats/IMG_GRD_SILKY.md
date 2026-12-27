# GRD (Silky) Image Format Specification

- **Tag**: `GRD`
- **Extensions**: `.grd`
- **Description**: Silky's compressed bitmap format
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ImageGRD.cs>

## Container Header

All multi-byte integers are **little-endian**.

| Offset | Size | Field | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | 4 | `Signature` | ASCII magic `CMP_` (`0x5F504D43` LE) |
| `0x04` | 8 | `Reserved` | Ignored header bytes (stream position jumps to `0x0C`) |
| `0x0C` | ... | `Payload` | Okumura 1989 LZSS compressed Windows BMP stream |

## Compression

The payload starting at byte offset `0x0C` is compressed with standard Okumura 1989 LZSS using:

- `FrameSize`: `0x1000` (4096 bytes)
- `FrameInitPos`: `0x0FEE` (4078)
- `FrameFill`: `0x20` (ASCII space)

Control bytes are read LSB-first (`bit = 1, 2, 4, ..., 128`). A set bit emits a single literal byte; a clear bit reads a 2-byte back-reference `(lo, hi)` where:

- `offset = ((hi & 0xF0) << 4) | lo`
- `length = 3 + (hi & 0x0F)`

## Decompressed Payload

The decompressed byte stream is a standard Windows Device Independent Bitmap (`BM` signature):

- `BITMAPCOREHEADER` (`header_size == 12`): 16-bit width/height, 1/4/8-bit (BGR 3-byte palette), or 24-bit BGR.
- `BITMAPINFOHEADER` (`header_size >= 40`): 32-bit signed width/height (negative height indicates top-down row order), `BI_RGB` (`0`) uncompressed pixel data in 8-bit paletted (BGRA 4-byte palette), 16-bit BGR555, 24-bit BGR, or 32-bit BGRA/BGRX.
- Each scanline is padded to a 4-byte boundary: `stride = ((width * bpp + 31) // 32) * 4`.
- For 32-bit BMPs where every alpha byte is `0x00`, the image is treated as opaque (`force_opaque=True`).

## Implementation Notes

- `read_meta()` decompresses only the first 54 bytes of the LZSS stream to parse the BMP header without inflating the full pixel buffer.
- Image dimensions are validated against `validate_image_dimensions` (`MAX_IMAGE_DIM`, `MAX_IMAGE_PIXELS`).
- Truncated headers, invalid signatures, unsupported BMP compression modes, or out-of-bounds pixel offsets raise `CorruptArchiveError`.
