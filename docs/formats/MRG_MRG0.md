# F&C Co. Resource Archive (`MRG/mrg0`) Specification

## Overview

The `MRG/mrg0` format is a flat, uncompressed resource archive container used by **F&C Co.** games (`.mrg`). It uses the 4-byte ASCII signature `mrg0` (`0x3067726D` little-endian), stores fixed-size 76-byte (`0x4C`) directory records with CP932 filenames, and concatenates entry payloads sequentially starting at `data_offset`.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/FC01/ArcMRG0.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/FC01/ArcMRG0.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (0x10 / 16 bytes at 0x00):                           |
| - Magic Signature: "mrg0" (4 bytes, 0x3067726D LE)          |
| - Entry Count (int32 LE)                                    |
| - Data Offset (uint32 LE)                                   |
| - Reserved (uint32 LE)                                      |
+-------------------------------------------------------------+
| Index Table (count * 0x4C bytes at 0x10):                   |
|   Per Entry (0x4C / 76 bytes):                              |
|   - Name (64 bytes / 0x40, null-terminated CP932)           |
|   - Size (uint32 LE, at +0x40)                              |
|   - Reserved / Padding (8 bytes, at +0x44..+0x4B)           |
+-------------------------------------------------------------+
| Raw Entry Payloads (contiguous, starting at Data Offset)    |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `mrg0` (`0x3067726D` little-endian). |
| `0x04` | 4 | `int32` | Number of entries (`count`). Must satisfy `0 < count < 0x40000`. |
| `0x08` | 4 | `uint32` | Base byte offset of the first entry payload (`data_offset`). |
| `0x0C` | 4 | `uint32` | Reserved field (written as `0`). |

---

## Index Entry Layout (`0x4C` / 76 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 64 (`0x40`) | `char[64]` | Null-terminated entry filename (CP932 / Shift-JIS, UTF-8 fallback on decode error). |
| `0x40` | 4 | `uint32` | Uncompressed payload size in bytes. |
| `0x44` | 8 | `byte[8]` | Reserved / padding bytes (ignored on read, zero-filled on write). |

---

## Entry Offsets & Compression

`MRG/mrg0` is non-hierarchical and uncompressed (`packed_size = None`). Entry offsets are computed cumulatively from the header's `data_offset`:

```
entry[0].offset = data_offset
entry[i].offset = entry[i - 1].offset + entry[i - 1].size
```

---

## Validation Rules

1. `file_size >= 0x10`.
2. Signature bytes at `0x00..0x04` must equal `b"mrg0"`.
3. `0 < count < 0x40000`.
4. `index_end = 0x10 + count * 0x4C` must satisfy `index_end <= data_offset <= file_size`.
5. Each entry must have a non-empty decoded name.
6. For every entry, `offset + size <= file_size`.
