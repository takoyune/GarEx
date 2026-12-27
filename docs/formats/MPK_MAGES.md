# MAGES Engine Archive (`MPK/MAGES`) Specification

## Overview

The `MPK/MAGES` archive format is the resource packaging container used by games built on the **MAGES engine** (`.mpk`). It stores a flat (non-hierarchical) directory of fixed-size 256-byte index records followed by raw file payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/NitroPlus/ArcMPK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/NitroPlus/ArcMPK.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (72 bytes at 0x00 .. 0x47):                          |
| - Magic Signature (4 bytes: "MPK\x00", uint32 LE 0x004B504D)|
| - Version / Reserved (4 bytes at 0x04)                      |
| - Entry Count (int32 LE at 0x08)                            |
| - Reserved / Padding (0x3C bytes at 0x0C .. 0x47)           |
+-------------------------------------------------------------+
| Directory Index Table at 0x48 (256 bytes * count):          |
| - Offset (int64 LE at +0x00)                                |
| - Size / Packed Size (uint32 LE at +0x08)                   |
| - Reserved / High Size (4 bytes at +0x0C)                   |
| - Unpacked Size (uint32 LE at +0x10)                        |
| - Reserved / High Unpacked Size (4 bytes at +0x14)          |
| - Filename (224 bytes / 0xE0 at +0x18, NUL-terminated)      |
| - Trailing Padding (8 bytes at +0xF8 .. +0xFF)              |
+-------------------------------------------------------------+
| File Payloads (referenced by entry offset and size)         |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"MPK\x00"` (`0x004B504D` LE). |
| `0x04` | 4 | `bytes` | Version / header metadata (not strictly checked during open). |
| `0x08` | 4 | `int32` | Number of entries (`count`). Must satisfy `0 < count < 0x40000`. |
| `0x0C` | 60 | `bytes` | Reserved / header padding up to index start at `0x48`. |

---

## Directory Entry (`0x100` = 256 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `+0x00` | 8 | `int64` | Absolute byte offset of file payload inside the archive. |
| `+0x08` | 4 | `uint32` | Stored (packed) payload size in bytes. |
| `+0x0C` | 4 | `bytes` | Reserved / upper 32 bits of size. |
| `+0x10` | 4 | `uint32` | Unpacked payload size in bytes. |
| `+0x14` | 4 | `bytes` | Reserved / upper 32 bits of unpacked size. |
| `+0x18` | 224 | `char[0xE0]` | NUL-terminated entry filename (decoded as Shift-JIS / `cp932`). |
| `+0xF8` | 8 | `bytes` | Trailing padding to align entry size to `0x100` bytes. |

---

## Validation Rules

- Archive length must be at least `0x48` bytes.
- Magic bytes at `0x00` must equal `b"MPK\x00"`.
- Entry count at `0x08` must satisfy `0 < count < 0x40000`.
- Index table must fit within the archive: `0x48 + count * 0x100 <= file_size`.
- Every entry must satisfy `0 <= offset <= file_size` and `offset + stored_size <= file_size`.
- Any violation raises `CorruptArchiveError`.

---

## Extraction Behavior

- `MPK/MAGES` is read-only (`can_write = False`).
- Entries store `size = unpacked_size if unpacked_size else stored_size` and `packed_size = stored_size` when `unpacked_size` is non-zero and differs from `stored_size`.
- `read_entry()` reads raw payload bytes of length `packed_size` (if set) or `size` starting at `entry.offset`.
