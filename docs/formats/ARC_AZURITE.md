# Silky AZURITE Archive (`ARC/AZURITE`, `.arc`) Specification

## Overview

`ARC/AZURITE` is a headerless, non-hierarchical resource archive format used by Silky's visual novel engine. Archives carry the `.arc` file extension and store entries either uncompressed or compressed with standard Okumura 1989 LZSS.

Canonical upstream reference:
- [https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcAzurite.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcAzurite.cs)

---

## Binary Layout

```
+-------------------------------------------------------------------+
| Header (4 bytes)                                                  |
| - index_size (uint32 little-endian)                               |
+-------------------------------------------------------------------+
| Directory Index (index_size bytes, starting at 0x04)              |
| Variable-length records packed sequentially until 4 + index_size: |
| - name_length   (uint8, must be > 0)                              |
| - name_bytes    (name_length bytes, encrypted CP932)              |
| - packed_size   (uint32 big-endian)                               |
| - unpacked_size (uint32 big-endian)                               |
| - offset        (uint32 big-endian)                               |
+-------------------------------------------------------------------+
| File Payloads (starting at 4 + index_size)                        |
| Raw bytes (packed_size == unpacked_size) or Okumura LZSS stream   |
+-------------------------------------------------------------------+
```

Note the mixed endianness: the 4-byte `index_size` header is **little-endian**, while each directory record's `packed_size`, `unpacked_size`, and `offset` fields are **big-endian**.

---

## Filename Decryption

Each directory record begins with a 1-byte `name_length` followed by `name_length` encrypted CP932 bytes. Unlike `ARC/AI6WIN` (which uses fixed `0x104`-byte buffers and decreasing-byte **subtraction** starting at `name_length + 1`), `ARC/AZURITE` decrypts filenames using decreasing-byte **addition** starting at `name_length`:

1. Reject if `name_length == 0`.
2. Initialize `key = name_length & 0xFF`.
3. For each byte `i` from `0` to `name_length - 1`:
   - `decrypted[i] = (raw[i] + key) & 0xFF`
   - `key = (key - 1) & 0xFF`
   - Reject control characters (`< 0x20`) and invalid filename characters (`<>:"/\|?*`).
4. Decode the resulting `name_length` bytes strictly as CP932.

---

## Validation Constraints

- File extension (when stream path is available) must be `.arc`.
- `10 <= index_size < file_size - 4`.
- First byte of the index (`name_length` of the first entry) must be non-zero.
- Index records must consume `index_size` bytes exactly with no truncated trailing record.
- `1 <= entry_count <= 0x40000`.
- For every entry:
  - Decrypted filename must be non-empty, contain no invalid characters, and decode as valid CP932.
  - `offset >= 4 + index_size`.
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
