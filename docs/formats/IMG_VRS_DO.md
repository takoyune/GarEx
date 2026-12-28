# VRS/DO — D.O. Image Format (Ikura)

- **Tag**: `VRS/DO`
- **Extensions**: `vrs`
- **Type**: Compressed 8-bit paletted raster image (top-down, 256-color palette)
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Ikura/ImageVRS.cs>

## Header Layout

An 8-byte header is read for metadata, followed by 4 reserved bytes before the palette at offset `0x0C` (12), little-endian:

| Offset | Size | Type | Description |
|--------|------|------|-------------|
| `0x00` | 4 | `uint32` / `bytes` | Magic signature `0x00004F44` (`b"DO\x00\x00"`) |
| `0x04` | 2 | `uint16` | Image width in pixels |
| `0x06` | 2 | `uint16` | Image height in pixels |
| `0x08` | 4 | `bytes` | Unread / reserved bytes (reader seeks to offset `0x0C`) |

## Palette

- **Offset**: `0x0C` (12)
- **Size**: `0x300` (768) bytes — 256 entries, 3 bytes per entry
- **Channel order**: `(B, R, G)` on disk:
  - `R = palette[i * 3 + 1]`
  - `G = palette[i * 3 + 2]`
  - `B = palette[i * 3 + 0]`

## Compressed Pixel Stream

- **Offset**: `0x30C` (780), immediately following the palette
- **Unpacked size**: `width * height` bytes (8-bit palette indices, top-down)
- **Algorithm**: Control-byte LZSS/RLE hybrid stream:

  While `dst < width * height`, read control byte `ctl`:

  1. **Literal run** (`(ctl & 0xC0) == 0`):
     - `count = ctl & 0x3F`
     - If `count == 0`: `count = read_u8() + 0x40`
     - Read `count` raw palette index bytes directly into `output[dst : dst + count]`.

  2. **RLE run** (`(ctl & 0xC0) != 0` and `(ctl & 0x80) == 0`):
     - `count = ctl & 0x3F`
     - If `count == 0`: `count = read_u8() + 0x40`
     - `count += 1`
     - Copy `output[dst - 1]` forward `count` times (overlapped repeat).

  3. **Back-reference** (`(ctl & 0x80) != 0`):
     - `offset = (read_u8() | ((ctl & 0x0F) << 8)) + 1`
     - `count = (ctl >> 4) & 0x07`
     - If `count == 0`: `count = read_u8() + 8`
     - `count += 2`
     - Copy `count` bytes from `output[dst - offset]` to `output[dst]` byte-by-byte (allowing overlapping matches where `offset < count`).

## Decoding Notes

1. Validate the 8-byte header signature equals `b"DO\x00\x00"`.
2. Read `width` and `height` as unsigned 16-bit little-endian integers at offsets `0x04` and `0x06`, validating against positive and maximum dimension/pixel limits.
3. Seek to offset `0x0C` (12) and read the full `0x300`-byte `(B, R, G)` palette.
4. Decompress `width * height` palette index bytes with strict bounds checking for truncated input, RLE underflow (`dst == 0`), invalid back-reference offsets (`offset > dst`), and output overflow (`dst + count > width * height`).
5. Expand the 8-bit indexed buffer through the palette into top-down `RGB` pixel data.

## Limitations

- Encoding/writing is not implemented.
