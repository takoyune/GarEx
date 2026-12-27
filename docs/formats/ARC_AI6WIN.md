# Silky AI6WIN Archive (`ARC/AI6WIN`, `.arc`) Specification

## Overview

`ARC/AI6WIN` is a headerless resource archive format used by Silky's AI6WIN visual novel engine. Archives carry the `.arc` file extension, support hierarchical paths separated by `/`, and store entries either uncompressed or compressed with standard Okumura 1989 LZSS.

Canonical upstream reference:
- [https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcAi6Win.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcAi6Win.cs)

---

## Binary Layout

```
+-------------------------------------------------------------------+
| Header (4 bytes)                                                  |
| - entry_count (int32 little-endian)                               |
+-------------------------------------------------------------------+
| Directory Index (entry_count * 272 bytes, starting at 0x04)       |
| Each record (0x110 = 272 bytes):                                  |
| - Encrypted CP932 filename buffer (0x104 = 260 bytes)             |
| - packed_size   (uint32 big-endian)                               |
| - unpacked_size (uint32 big-endian)                               |
| - offset        (uint32 big-endian)                               |
+-------------------------------------------------------------------+
| File Payloads (starting at 4 + entry_count * 272)                 |
| Raw bytes (packed_size == unpacked_size) or Okumura LZSS stream   |
+-------------------------------------------------------------------+
```

Note the mixed endianness: the 4-byte `entry_count` header is **little-endian**, while each directory record's `packed_size`, `unpacked_size`, and `offset` fields are **big-endian**.

---

## Filename Decryption

Each directory record begins with a `0x104`-byte (260-byte) buffer containing a null-terminated (or full-length if no `0x00` terminator is present) encrypted CP932 filename:

1. Find the index of the first `0x00` byte (`name_length`).
   - If `name_length == 0`, the record is invalid.
   - If no `0x00` byte is found, `name_length = 0x104`.
2. Initialize `key = (name_length + 1) & 0xFF`.
3. For each byte `j` from `0` to `name_length - 1`:
   - `decrypted[j] = (buffer[j] - key) & 0xFF`
   - `key = (key - 1) & 0xFF`
   - Reject control characters (`< 0x20`) and invalid filename characters (`<>:"\|?*`); `/` is permitted for hierarchical paths.
4. Decode the resulting `name_length` bytes strictly as CP932.

---

## Validation Constraints

- File extension (when stream path is available) must be `.arc`.
- `0 < entry_count <= 0x40000`.
- `4 + entry_count * 0x110 <= file_size`.
- For every entry:
  - Decrypted filename must be non-empty, contain no invalid characters, and decode as valid CP932.
  - `offset >= 4 + entry_count * 0x110`.
  - `offset + packed_size <= file_size`.
  - `unpacked_size <= DEFAULT_MAX_DECOMPRESS_SIZE` (256 MiB guard).

---

## Decompression

- If `packed_size == unpacked_size`, the payload is stored raw (uncompressed).
- If `packed_size != unpacked_size`, the payload is compressed using standard Okumura 1989 LZSS:
  - Ring buffer size: `0x1000` (4096 bytes)
  - Initial write position: `0xFEE` (4078)
  - Initial fill byte: `0x00`
  - Shared implementation: `garex.backends.native.lzss.decompress_lzss`.
