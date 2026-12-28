# IGF (Silky) Image Format Specification

- **Tag**: `IGF`
- **Extensions**: `.igf`
- **Description**: Silky's image format
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ImageIGF.cs>

## Container Header

All multi-byte integers are **little-endian**. Header size is `0x14` (20 bytes).

| Offset | Size | Type | Field | Description |
| :--- | :--- | :--- | :--- | :--- |
| `0x00` | 4 | ASCII | `Signature` | Magic `ZEUS` (`0x5355455A` LE) |
| `0x04` | 4 | `uint32` | `Width` | Image width in pixels |
| `0x08` | 4 | `uint32` | `Height` | Image height in pixels |
| `0x0C` | 4 | `int32` | `UnpackedSize` | Expected decompressed payload size in bytes (used when packed) |
| `0x10` | 4 | `uint32` | `Flags` | Bit `31` (`0x80000000`): LZSS-packed flag; low byte (`0xFF`): bit depth (`0` defaults to `32`) |
| `0x14` | ... | bytes | `Payload` | Raw or Okumura 1989 LZSS compressed pixel buffer |

## Compression

When `Flags & 0x80000000` is non-zero, the payload starting at offset `0x14` is compressed with standard Okumura 1989 LZSS:

- `FrameSize`: `0x1000` (4096 bytes)
- `FrameInitPos`: `0x0FEE` (4078)
- `FrameFill`: `0x20` (ASCII space)

Control bytes are read LSB-first (`bit = 1, 2, 4, ..., 128`). A set bit emits one literal byte; a clear bit reads a 2-byte back-reference `(lo, hi)` where:

- `offset = ((hi & 0xF0) << 4) | lo`
- `length = 3 + (hi & 0x0F)`

When `Flags & 0x80000000` is zero, the payload at offset `0x14` is stored uncompressed with length `height * (width * bpp / 8)`.

## Pixel Format

Pixels are stored **bottom-up** with row stride `width * (bpp // 8)` (no scanline alignment padding) and flipped to top-down order on decode:

| BPP | Source Layout | Output Mode |
| :--- | :--- | :--- |
| `8` | Grayscale (`Gray8`) | `L` |
| `24` | `BGR24` | `RGB` |
| `32` | `BGRA32` | `RGBA` |

If the low byte of `Flags` is `0`, `bpp` defaults to `32`.

## Implementation Notes

- Image dimensions are validated with `validate_image_dimensions` (`MAX_IMAGE_DIM`, `MAX_IMAGE_PIXELS`).
- Truncated headers, invalid signatures, unsupported bit depths, negative or undersized `UnpackedSize`, empty packed payloads, and short pixel buffers raise `CorruptArchiveError`.
- `read_meta()` parses only the 20-byte header without decompressing the pixel payload.
