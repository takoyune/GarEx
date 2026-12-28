# WM2 — F&C Co. (FC01) Bitmap Mask Format

## Overview

| Property | Value |
| --- | --- |
| Format Tag | `WM2` |
| Engine | FC01 (F&C Co.) |
| Extensions | `.wm2` |
| Signature | `0x00302E32` (`b"2.0\x00"`, little-endian uint32) |
| Bits per Pixel | 8 (`Gray8`, single-channel grayscale mask) |
| Row Order | Top-down |
| Compression | Sparse row spans (uncompressed pixel slices) |
| Reference | [ImageWM2.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/FC01/ImageWM2.cs) |

## File Layout

All multi-byte integers are little-endian.

### Header (12 bytes)

| Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `uint32` | Magic signature: `0x00302E32` (`b"2.0\x00"`). |
| `0x04` | 4 | `uint32` | Image width in pixels. |
| `0x08` | 4 | `uint32` | Image height in pixels. |

### Row Table (at `0x0C`, `height * 16` bytes)

Immediately after the header is an array of `height` row descriptor entries, each 16 bytes (`4 × int32`):

| Entry Offset | Size | Type | Description |
| --- | --- | --- | --- |
| `0x00` | 4 | `int32` | Active flag (`0` = empty/all-zero row; non-zero = read pixel span). |
| `0x04` | 4 | `int32` | Destination X offset within the row (in pixels). |
| `0x08` | 4 | `int32` | Span length in bytes (pixels). |
| `0x0C` | 4 | `int32` | Byte offset to span data relative to `data_pos = 12 + height * 16`. |

### Pixel Data Section (at `data_pos = 12 + height * 16`)

Contains raw 8-bit grayscale (`Gray8`) span payloads referenced by active row table entries. Unreferenced pixels remain `0x00`.

## Decoding Procedure

1. Verify the stream is at least 12 bytes long.
2. Verify signature equals `b"2.0\x00"` (`0x00302E32`).
3. Read `width` and `height` and validate dimensions against safe bounds.
4. Compute `data_pos = 12 + height * 16` and verify the row table is present.
5. Allocate a zero-initialized output buffer of size `width * height`.
6. For each row `y` in `0 .. height - 1`:
   - Read `(flag, x_offset, length, rel_offset)` from the row table.
   - If `flag == 0`, skip the row (remains zero-filled).
   - Validate `0 <= x_offset`, `0 <= length`, `x_offset + length <= width`, and `0 <= rel_offset`.
   - Validate `data_pos + rel_offset + length <= stream_length`.
   - Seek to `data_pos + rel_offset`, read `length` bytes, and copy to `output[y * width + x_offset : y * width + x_offset + length]`.
7. Return the decoded image as mode `"L"` (`Gray8`).

## Validation Notes

- The reference handler accepts dimensions in `1 .. 0x8000`; the GarEx decoder enforces `validate_image_dimensions` (`MAX_IMAGE_DIM = 16384`, `MAX_IMAGE_PIXELS = 64_000_000`) to guard against excessive allocations.
- Invalid signatures, truncated headers, truncated row tables, negative or out-of-bounds row spans, and truncated span payloads raise `CorruptArchiveError`.
- Write support is not implemented in the reference format handler.
