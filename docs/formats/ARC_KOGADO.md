# Kogado Archive (`ARC/KOGADO`, `.arc`) Specification

## Overview

`ARC/KOGADO` is a hierarchical resource archive format used by Kogado engine titles. Archives carry the `.arc` extension, begin with an inverted `'ARCW'` magic signature, obfuscate index and entry streams with XOR `0xFF`, and compress index chunks as well as standard and `DDS` entry payloads with Okumura 1989 LZSS.

Canonical upstream reference:
- [https://github.com/morkt/GARbro/blob/master/ArcFormats/Kogado/ArcARC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Kogado/ArcARC.cs)

---

## Binary Layout

```
+-------------------------------------------------------------------+
| Header (0x10 bytes)                                               |
| 0x00: signature    (uint32 LE) = 0xA8BCADBE ('ARCW' ^ 0xFFFFFFFF) |
| 0x04: reserved     (8 bytes)                                      |
| 0x0C: base_offset  (uint32 LE) base added to all entry offsets    |
+-------------------------------------------------------------------+
| Chunk 0: Filenames Table (UTF-16LE null-terminated strings)       |
| - chunk_size     (int32 LE, includes 12-byte chunk header)        |
| - chunk_type     (int32 LE)                                       |
| - unpacked_size  (int32 LE)                                       |
| - payload: XOR 0xFF then Okumura LZSS                             |
+-------------------------------------------------------------------+
| Chunk 1: Sectioned Index Table                                    |
| - Same 12-byte chunk header + XOR 0xFF + Okumura LZSS framing     |
+-------------------------------------------------------------------+
| File Payloads (referenced relative to base_offset)                |
| - Generic / DDS entries: XOR 0xFF + Okumura LZSS                  |
| - OVA entries: XOR 0xFF raw stream prefixed by shared OVA header  |
+-------------------------------------------------------------------+
```

---

## Index Structure

The decompressed index chunk starts with `section_count` (`int32 LE`), followed by `section_count` sequential sections:

```
Section Header (0x10 bytes):
- tag          (4 bytes ASCII, e.g. "DDS\0", "OVA\0", or generic)
- reserved     (4 bytes)
- count        (int32 LE) number of entries in section
- section_size (int32 LE) byte length following this 16-byte header

Section Body:
- name_offsets: count * int32 LE (byte offsets into filenames chunk)
- layout table: depends on section tag
```

### Section Layouts

- **Generic sections** (any tag other than `DDS\0` or `OVA\0`):
  - `count` records of `0x10` bytes: `(rel_offset: u32, packed_size: u32, reserved: u32, unpacked_size: u32)`.
  - `entry.offset = rel_offset + base_offset`.
  - Payload is always XOR `0xFF` followed by Okumura LZSS decompression truncated to `unpacked_size`.

- **`DDS\0` sections**:
  - `header_count` (`int32 LE`), followed by `header_count` records of `0x0C` bytes: `(flags: u32, width: u32, height: u32)`.
  - `count` records of `0x14` bytes: `(rel_offset: u32, packed_size: u32, reserved: u32, unpacked_size: u32, header_id: i32)`.
  - Raw entry extraction is XOR `0xFF` followed by Okumura LZSS decompression to `unpacked_size`.

- **`OVA\0` sections**:
  - `reserved` (`int32 LE`), `header_count` (`int32 LE`), followed by `header_count` variable-length headers: `(reserved: i32, reserved: i32, header_len: i32, header_bytes[header_len])`.
  - `count` records of `0x0C` bytes: `(rel_offset: u32, unpacked_size: u32, header_id: i32)`.
  - Stored payload size on disk is `unpacked_size - len(header)`.
  - Entry extraction reads the stored bytes, XORs with `0xFF`, and prepends the shared `header` without LZSS decompression.

---

## Obfuscation & Compression

- **Stream obfuscation**: Every byte in index chunks and entry payloads is XORed with `0xFF`.
- **Compression**: Standard Okumura 1989 LZSS (`0x1000`-byte ring buffer, initial position `0xFEE`, fill byte `0x00`), via the shared helper `garex.backends.native.lzss.decompress_lzss`.

---

## Validation Constraints

- Header signature must equal `0xA8BCADBE` and `base_offset <= file_size`.
- Both index chunks must satisfy `12 < chunk_size <= remaining` and `0 < unpacked_size <= DEFAULT_MAX_DECOMPRESS_SIZE`.
- Section counts, entry counts, header counts, and header indices are strictly bounds-checked.
- Filename offsets must fall within the filenames chunk and decode strictly as UTF-16LE.
- Every entry's on-disk byte range must lie within `[0, file_size]` and its `unpacked_size` must not exceed `DEFAULT_MAX_DECOMPRESS_SIZE`.
- `OVA` entry `unpacked_size` must be at least the length of its referenced prefix header.
