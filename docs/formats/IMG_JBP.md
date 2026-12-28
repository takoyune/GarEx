# JBP (SVIU System) Image Format

- **Tag**: `JBP`
- **Description**: SVIU System image format
- **Extensions**: `.jbp`
- **Color depth**: 24-bit RGB (decoded from YCbCr 4:2:0 DCT macroblocks)
- **Endianness**: Little-endian
- **Reference**: <https://github.com/morkt/GARbro/blob/master/ArcFormats/Sviu/ImageJBP.cs>

## File Header (`0x24` bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `char[4]` | `signature` | Magic bytes `JBP1` (`0x3150424A` little-endian) |
| `0x04` | 4 | `int32` | `data_pos` | Offset to the Huffman/quantization payload relative to the start of the JBP header |
| `0x08` | 4 | `uint32` | `format` | Format flags (alignment mode in bits 28–29; quantization table flag in bit 27) |
| `0x0C` | 4 | `bytes` | `reserved` | Unused by the decoder |
| `0x10` | 2 | `uint16` | `width` | Image width in pixels |
| `0x12` | 2 | `uint16` | `height` | Image height in pixels |
| `0x14` | 8 | `bytes` | `reserved` | Unused by the decoder |
| `0x1C` | 4 | `int32` | `dc_length` | Byte length of the DC bitstream |
| `0x20` | 4 | `int32` | `ac_length` | Byte length of the AC bitstream |

`read_meta` reads the first `0x20` bytes and reports `width`, `height`, and `bpp = 24`.

### Alignment Modes

Selected by `(format >> 28) & 3`:

| Value | Aligned Width | Aligned Height |
| --- | --- | --- |
| `0` | `(width + 7) & ~7` | `(height + 7) & ~7` |
| `1` | `(width + 0xF) & ~0xF` | `(height + 0xF) & ~0xF` |
| `2` | `(width + 0x1F) & ~0x1F` | `(height + 0x0F) & ~0x0F` |
| `3` | Invalid | Raises `CorruptArchiveError` |

Macroblocks are `16x16` pixels (`blocks_x = aligned_width >> 4`, `blocks_y = aligned_height >> 4`).

## Payload Layout (starting at `data_pos`)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | `0x40` | `uint32[16]` | `dc_freq` | Symbol frequencies for the 16-leaf DC Huffman tree |
| `0x40` | `0x40` | `uint32[16]` | `ac_freq` | Symbol frequencies for the 16-leaf AC Huffman tree |
| `0x80` | `0x10` | `uint8[16]` | `run_base` | Stored as `value - 1`; decoder adds `1` to each byte |
| `0x90` | `0x40` | `uint8[64]` | `quant_y` | Luma quantization table (applied when `format & 0x08000000 != 0`) |
| `0xD0` | `0x40` | `uint8[64]` | `quant_c` | Chroma quantization table (applied when `format & 0x08000000 != 0`) |
| `0x110` | `dc_length` | `bytes` | `dc_bits` | LSB-first (bit-reversed byte) DC bitstream |
| `0x110 + dc_length` | `ac_length` | `bytes` | `ac_bits` | LSB-first (bit-reversed byte) AC bitstream |

If `format & 0x08000000` is clear, both quantization tables default to all zeros.

## Decoding Algorithm

1. Construct two 16-leaf Huffman trees (`tree_dc`, `tree_ac`) from `dc_freq` and `ac_freq`.
2. Decode DC coefficients differentially across all `blocks_x * blocks_y` macroblocks (6 blocks per macroblock: 4 Y, 1 Cb, 1 Cr). Each Huffman symbol is the bit count `n`:
   - If `n > 0`, read `n` bits into `v`; if `v < 2^(n-1)`, convert via `v -= 2^n - 1`.
   - Accumulate `prev_v += v` and store `(short)prev_v`.
3. For each macroblock in row-major order:
   - Decode up to 63 AC coefficients per block using `tree_ac` and the JBP zigzag order:
     - Symbol `15`: end of block (EOB).
     - Symbol `0`: read consecutive `1` bits to obtain `node_idx`, then advance `i += run_base[node_idx]`.
     - Symbol `1..14`: read signed `n`-bit value and store at `dct[zigzag[i]]`, `i += 1`.
   - Run the integer 8x8 inverse DCT with `quant_y` (blocks 0–3) and `quant_c` (blocks 4–5).
   - Convert the 4:2:0 YCbCr macroblock to RGB with clamped fixed-point coefficients (`bias = 0x180`, clamp table offset `0x100`).
4. Crop the decoded `aligned_width x aligned_height` surface to the top-left `width x height` pixels.

## Validation Rules

- Header must be at least `0x20` bytes for `read_meta` and `0x24` bytes for `decode`, starting with `b"JBP1"`.
- `width`, `height`, and aligned dimensions must pass `validate_image_dimensions`.
- Alignment mode `3` raises `CorruptArchiveError`.
- `data_pos`, `dc_length`, and `ac_length` must be non-negative and stay within stream bounds.
- Unexpected EOF in either bitstream or an out-of-range AC zero-run index raises `CorruptArchiveError`.

## Notes

- Encoding (`Write`) is not implemented in the reference decoder.
