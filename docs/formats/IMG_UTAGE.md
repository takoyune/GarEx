# IMG_UTAGE — Utage Engine Encrypted Image

- **Tag**: `UTAGE`
- **Extensions**: none declared (detected by signature)
- **Category**: Image (XOR-obfuscated PNG / JPEG)
- **Reference**: [`ImageUTAGE.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Unity/Utage/ImageUTAGE.cs)

## Overview

`UTAGE` wraps a standard PNG or JPEG image stream with a positional,
self-inverse conditional XOR cipher using a 16-byte UTF-8 key.

## Encryption Scheme

- **Default key (`KnownKey`)**: `b"InputOriginalKey"` (16 bytes)
- **Transform**: For each byte `b` at stream offset `pos`, let `k = key[pos % len(key)]`:
  - If `b == 0x00` or `b == k`: output `b` unchanged.
  - Otherwise: output `b ^ k`.

Because the two fixed points (`0x00` and `k`) map to themselves and every other
value satisfies `b ^ k != 0x00` and `b ^ k != k`, the transform is an exact
involution (identical for encryption and decryption).

## Signature Detection

| Inner Format | Plaintext Magic | Encrypted Prefix (with `KnownKey`) | Little-Endian `uint32` |
|--------------|-----------------|------------------------------------|------------------------|
| PNG | `\x89PNG\r\n\x1a\n` | `\xC0\x3E\x3E\x32...` | `0x323E3EC0` |
| JPEG | `\xFF\xD8\xFF` | `\xB6\xB6\x8F` (fallback signature `0`) | varies |

1. Streams shorter than 4 bytes are rejected.
2. When the first 8 decrypted bytes equal `\x89PNG\r\n\x1a\n`, the payload is treated as PNG.
3. When the first 3 decrypted bytes equal `\xFF\xD8\xFF`, the payload is treated as JPEG.
4. All other signatures are rejected.

## Metadata & Decoding

1. **PNG payload**:
   - Decrypted PNG bytes are parsed and decoded using the pure-Python PNG decoder
     (`IHDR`, `PLTE`, `tRNS`, `IDAT`, `IEND` chunks, CRC verification, all 5 PNG
     scanline filters, and Adam7 interlacing).
   - Dimensions are validated against `MAX_IMAGE_DIM` and `MAX_IMAGE_PIXELS`.
   - `read_meta()` returns `ImageMeta(width, height, bpp, format="UTAGE")`.
   - `decode()` returns a top-down `DecodedImage`.
2. **JPEG payload**:
   - `read_meta()` scans JPEG marker segments to locate a Start of Frame marker
     (`SOF0`–`SOF3`, `SOF5`–`SOF7`, `SOF9`–`SOF11`, `SOF13`–`SOF15`) and extracts
     `width`, `height`, and `bpp = components * 8`, validated against dimension limits.
   - `decode()` raises `UnsupportedFormatError` because pure-Python JPEG pixel
     decoding is not implemented without external dependencies.

## Validation Rules

1. Stream must be non-empty and match either the encrypted PNG or encrypted JPEG prefix.
2. Corrupt/truncated PNG headers, CRC mismatches, invalid dimensions, or truncated JPEG SOF markers raise `CorruptArchiveError`.
3. Format writing (`UtageFormat.Write`) is not implemented in the reference format.
