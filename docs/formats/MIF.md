# BasiL Archive (`MIF`) Specification

## Overview

The `MIF` archive format (`.mif`) is the resource packaging container used by **BasiL** visual novel engine titles. It stores a flat (non-hierarchical) directory of fixed-width CP932-encoded filenames alongside explicit absolute payload offsets and byte sizes.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Basil/ArcMIF.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Basil/ArcMIF.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
| - Magic Signature (4 bytes: "MIF\0", 0x0046494D LE)         |
| - Entry Count (int32 LE, valid range: 1..0xFFFFF)           |
+-------------------------------------------------------------+
| Directory Index Table at 0x08 (24 bytes * count):           |
| - Filename (16 bytes, NUL-terminated/padded CP932)          |
| - Payload Offset (uint32 LE)                                |
| - Payload Size (uint32 LE)                                  |
+-------------------------------------------------------------+
| Raw File Payloads (uncompressed, unencrypted)               |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"MIF\0"` (`0x0046494D` little-endian). |
| `0x04` | 4 | `int32` | Number of entries (`count`). Must satisfy `1 <= count <= 0xFFFFF`. |

Validation rules:
- `file_size >= 8`
- Magic bytes equal `b"MIF\x00"`
- `1 <= count <= 0xFFFFF`
- `8 + count * 0x18 <= file_size`
- For every entry: decoded filename is non-empty, `offset <= file_size`, and `size <= file_size - offset`

---

## Directory Entry (`0x18` = 24 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 16 | `char[16]` | Entry filename, NUL-terminated/padded Shift-JIS (`cp932`). |
| `0x10` | 4 | `uint32` | Absolute start offset of the entry payload in the archive. |
| `0x14` | 4 | `uint32` | Uncompressed payload size in bytes. |

---

## Payload Storage & Writing

Payloads are stored raw (uncompressed and unencrypted) at their declared absolute offsets. Extraction reads `entry.size` bytes starting at `entry.offset`.

Native archive creation (`can_write = True`) writes:
1. The 8-byte header (`"MIF\0"` and entry count).
2. `count` consecutive 24-byte directory records with CP932-encoded basenames (1..16 bytes, NUL-padded to 16 bytes), absolute `uint32` offsets, and `uint32` sizes.
3. Contiguous raw file payloads following the index table.
