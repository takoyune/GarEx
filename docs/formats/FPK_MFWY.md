# AdvSys_T Resource Archive (`FPK/MFWY`) Specification

## Overview

`FPK/MFWY` is a flat, uncompressed resource archive format used by AdvSys_T engine visual novels (`.fpk` files). It begins with the 4-byte ASCII magic `MFWY`, followed by an entry count, data offset, a fixed-size index table of 32-byte entries, and raw file payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/AdvSys/ArcAdvSysT.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/AdvSys/ArcAdvSysT.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (16 bytes / 0x10)                                    |
| - 0x00: Magic b"MFWY" (uint32 LE = 0x5957464D)              |
| - 0x04: Entry count (int32 LE)                              |
| - 0x08: Data offset (uint32 LE)                             |
| - 0x0C: Reserved (uint32 LE, 0 when written)                |
+-------------------------------------------------------------+
| Index Table at 0x10 (count * 0x20 bytes)                    |
| - Repeated `count` times:                                   |
|   - +0x00: Filename (24 bytes / 0x18, null-padded CP932)    |
|   - +0x18: Payload size in bytes (uint32 LE)                |
|   - +0x1C: Absolute payload offset (uint32 LE)              |
+-------------------------------------------------------------+
| Optional Padding (between 0x10 + count * 0x20 & data_offset)|
+-------------------------------------------------------------+
| Raw File Payloads starting at `data_offset`                 |
| - Referenced directly by each entry's (offset, size)        |
+-------------------------------------------------------------+
```

### Header (`0x10` = 16 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `b"MFWY"` (`0x5957464D` little-endian). |
| `0x04` | 4 | `int32` | Number of entries in the archive (`count`). |
| `0x08` | 4 | `uint32` | Byte offset where payload data begins (`data_offset`). |
| `0x0C` | 4 | `uint32` | Reserved field (ignored on read; written as `0`). |

### Index Table Entry (`0x20` = 32 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 24 | `char[24]` | Null-padded CP932 (Shift-JIS) filename (`0x18` bytes). |
| `0x18` | 4 | `uint32` | Uncompressed payload length in bytes. |
| `0x1C` | 4 | `uint32` | Absolute byte offset of the entry payload from file start. |

---

## Validation Constraints

- File length must be at least 16 bytes (`0x10`) and begin with `b"MFWY"`.
- `1 <= count < 0x40000` (262,144).
- `0x10 + count * 0x20 <= data_offset <= file_size`.
- Every entry filename must be non-empty and not whitespace-only after trimming at the first null byte.
- Every entry must satisfy `offset >= data_offset` and `offset + size <= file_size` (checked without overflow as `offset <= file_size and size <= file_size - offset`).

---

## Compression / Encryption

None. Entries are stored verbatim as raw byte slices at their declared offsets.

---

## Aliases & Metadata

- Canonical tag: `FPK/MFWY`
- Alias: `MFWY`
- Extension: `.fpk`
- Hierarchical: No (`IsHierarchic = false`)
- Write support: Yes (`can_write = True`)
