# CRI / PS2 Archive (`AFS`) Specification

## Overview

The `AFS` archive format is a flat, sector-aligned resource container (`.afs`) used by CRI Middleware titles and PlayStation 2 / visual novel releases. Payloads are stored uncompressed on `0x800` (2048-byte) boundaries, followed by a fixed-stride filename metadata table.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Cri/ArcAFS.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Cri/ArcAFS.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
| - Magic Signature (4 bytes ASCII: "AFS\0")                  |
| - Entry Count (int32 LE, 1 <= count <= 0xFFFFF)             |
+-------------------------------------------------------------+
| Entry Offset/Size Table (8 bytes * count at 0x08):          |
| - Offset (uint32 LE)                                        |
| - Size (uint32 LE)                                          |
+-------------------------------------------------------------+
| Optional Metadata Pointer (8 bytes, written by creator):    |
| - Metadata Offset (uint32 LE)                               |
| - Metadata Size (uint32 LE)                                 |
+-------------------------------------------------------------+
| Zero-padding to 0x800-byte sector boundary                  |
+-------------------------------------------------------------+
| File Payloads (each aligned to 0x800-byte boundary)         |
+-------------------------------------------------------------+
| Filename Metadata Table at align(last_off + last_size,0x800)|
| (0x30 = 48 bytes * count):                                  |
| - Filename (0x20 = 32 bytes, NUL-padded CP932/ASCII)        |
| - Reserved / Timestamp / Size (0x10 = 16 bytes)             |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"AFS\0"` (`0x00534641` LE). |
| `0x04` | 4 | `int32` | Number of entries (`1 <= count <= 0xFFFFF`). |

---

## Index Entry (`0x08` = 8 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Absolute offset of entry payload in archive. |
| `0x04` | 4 | `uint32` | Size of entry payload in bytes. |

---

## Metadata Table

The metadata table begins immediately after the last entry's payload, aligned up to a `0x800`-byte boundary:

```text
meta_offset = (last_offset + last_size + 0x7FF) & ~0x7FF
```

Each record is `0x30` (48) bytes:

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 32 | `char[32]` | NUL-terminated/padded filename string (must be non-empty). |
| `0x20` | 12 | `uint16[6]` | Timestamp fields (written as zeros by creator). |
| `0x2C` | 4 | `uint32` | Entry size in bytes (informational; matches index table). |

---

## Validation Rules

- Archive length must be at least 8 bytes and match magic `b"AFS\x00"`.
- Entry count must satisfy `1 <= count <= 0xFFFFF`.
- Index table end `8 + count * 8` must not exceed archive length.
- Every entry must satisfy `offset + size <= file_size`.
- Metadata table end `meta_offset + count * 0x30` must not exceed archive length.
- Every entry filename must be non-empty.

---

## Archive Creation

Creates a `0x800`-aligned `AFS` archive:
1. Validates `1 <= count <= 0xFFFFF`, non-empty CP932-encoded names shorter than 32 bytes, and 32-bit offset/size limits.
2. Reserves header, index table, and an 8-byte `(meta_offset, meta_size)` pointer, padded to `0x800`.
3. Writes each payload aligned to `0x800`-byte boundaries with zero-padding.
4. Appends the `count * 0x30` filename metadata table at `align(last_offset + last_size, 0x800)`.
5. Seeks to `0x00` and writes the header, index table, and metadata table pointer.
