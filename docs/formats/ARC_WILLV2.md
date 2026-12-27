# Will Co. Engine Resource Archive v2 (`ARC/WillV2`) Specification

## Overview

The `ARC/WillV2` archive format is the version 2 resource packaging format used by Will Co. / AdvHD / Pulltop visual novel game engines (commonly seen as `Rio.arc` and `.ar2` archives). Unlike `ARC/Will` (v1), which groups entries by extension with fixed-width CP932 names, `ARC/WillV2` uses a flat directory table with null-terminated UTF-16LE filenames.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcPulltop.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcPulltop.cs)

---

## File Structure

```text
+-------------------------------------------------------------+
| Header (8 bytes)                                            |
| - Entry Count (int32 little-endian)                         |
| - Index Size (uint32 little-endian)                         |
+-------------------------------------------------------------+
| Directory Index (Index Size bytes, starts at offset 8)      |
| Repeated Entry Count times:                                 |
| - File Size (uint32 little-endian)                          |
| - Relative Offset from base_offset (uint32 little-endian)   |
| - File Name (UTF-16LE, null-terminated by uint16 0x0000)    |
+-------------------------------------------------------------+
| Data Payloads (starts at base_offset = 8 + Index Size)      |
| - Raw stream, ROL(2)-obfuscated script, or .PSP LZSS stream |
+-------------------------------------------------------------+
```

---

## Header & Bounds Validation

| Offset | Type | Description |
|---|---|---|
| `0x00` | `int32` LE | Number of entries (`1 <= count <= 0x40000`) |
| `0x04` | `uint32` LE | Total byte size of the directory index |

Let `base_offset = 8 + index_size`. A valid archive requires:
- `index_size >= count * 12` (minimum record: 8-byte size/offset + 1 UTF-16LE code unit + 2-byte NUL).
- `base_offset <= 0xFFFFFFFF` and `index_size <= base_offset` (no uint32 overflow).
- `base_offset < file_size` (payload region exists).
- Every entry has a non-empty, NUL-terminated UTF-16LE filename without control characters (`< 0x20`) or invalid path characters.
- Every entry satisfies `offset >= base_offset` and `offset + size <= file_size`, where `offset = base_offset + rel_offset`.
- After parsing all `count` records, the index cursor must equal `base_offset` exactly (no trailing bytes inside the index).

---

## Entry Transformations

### Script Obfuscation (`.ws2`, `.json`)

Unless the archive filename contains `"Model"`, entries with `.ws2` or `.json` extensions are obfuscated byte-by-byte:
- **Decode (`read_entry`)**: rotate each byte right by 2 bits: `((b >> 2) | ((b << 6) & 0xFF))`.
- **Encode (`create`)**: rotate each byte left by 2 bits: `(((b << 2) & 0xFF) | (b >> 6))`.

### `.PSP` LZSS Decompression

When a `.psp` entry is opened (and not treated as a script file), its payload begins with a 4-byte `int32` LE `unpacked_size`, followed by a bitstream using a 4096-byte ring buffer (`frame_pos = 1`, zero-initialized):
- Read 8-bit control byte `ctl`, testing bits `1 << 0` through `1 << 7`:
  - **Bit set (1)**: copy 1 literal byte into output and `frame[frame_pos++ & 0xFFF]`.
  - **Bit clear (0)**: read two bytes `hi`, `lo`; `offset = (hi << 4) | (lo >> 4)`, `count = 2 + (lo & 0x0F)`; copy `count` bytes from `frame[offset++ & 0xFFF]` into output and `frame[frame_pos++ & 0xFFF]`.

---

## Archive Creation (`can_write = True`)

1. Encode each basename as UTF-16LE and compute `index_size = sum(8 + len(utf16_name) + 2)`.
2. Write entry payloads sequentially starting at `base_offset = 8 + index_size`, applying `ROL(2)` to `.ws2` and `.json` files, recording each entry's `size` and relative offset (starting from `0`).
3. Seek to offset `0` and write `count` (`int32` LE), `index_size` (`uint32` LE), and all directory records `(size, rel_offset, utf16_name, 0x0000)`.
