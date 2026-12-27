# Silky's Engine Archive (`MFG`) Specification

## Overview

The `MFG` archive format (`.mfg`, `.mfm`, `.mfs`) is the `ALPF` resource packaging container used by **Silky's** visual novel engine. It stores a flat (non-hierarchical) directory of fixed-width CP932-encoded filenames and start offsets; entry sizes are derived from consecutive entry offsets.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcMFG.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcMFG.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
| - Magic Signature (4 bytes ASCII: "ALPF", 0x46504C41 LE)    |
| - Entry Count (int32 LE, valid range: 1..0xFFFFF)           |
+-------------------------------------------------------------+
| Directory Index Table at 0x08 (20 bytes * count):           |
| - Filename (16 bytes, NUL-terminated/padded CP932)          |
| - Payload Offset (uint32 LE)                                |
+-------------------------------------------------------------+
| Raw File Payloads (contiguous, sizes inferred from offsets) |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"ALPF"` (`0x46504C41` little-endian). |
| `0x04` | 4 | `int32` | Number of entries (`count`). Must satisfy `1 <= count <= 0xFFFFF`. |

Validation rules:
- `file_size >= 8 + count * 0x14`
- `1 <= count <= 0xFFFFF`
- For every entry: decoded filename is non-empty and `offset <= file_size`
- For every entry `i`: `next_offset >= offset` and `next_offset <= file_size`

---

## Directory Entry (`0x14` = 20 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 16 | `char[16]` | Entry filename, NUL-terminated/padded Shift-JIS (`cp932`). |
| `0x10` | 4 | `uint32` | Absolute start offset of the entry payload in the archive. |

### Entry Size Calculation

The index does not store explicit entry sizes. For entry `i`:

- If `i + 1 < count`: `size = entries[i + 1].offset - entries[i].offset`
- If `i == count - 1`: `size = file_size - entries[i].offset`

---

## Payload Storage

Payloads are stored raw (uncompressed and unencrypted) at their declared absolute offsets. Extraction reads `entry.size` bytes starting at `entry.offset`. Archive creation is not supported (`can_write = False`).
