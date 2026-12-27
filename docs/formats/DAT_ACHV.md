# An*tique DAT/ACHV (.dat) Format Specification

## Overview

The `DAT/ACHV` format is a flat, uncompressed resource archive container used by **An*tique**. It consists of a 20-byte header with the `ACHV` signature, a fixed-size index table of 16-byte entry records, a contiguous block of null-terminated filenames, and raw entry payloads.

- **Developer**: An*tique
- **Tag**: `DAT/ACHV`
- **Aliases**: `ACHV`, `ANTIQUE/DAT`
- **Default Extensions**: `.dat`
- **Read/Write**: Read/Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcDAT.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Antique/ArcDAT.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (20 bytes, 0x14):                                          |
|   0x00: magic = "ACHV" (uint32 LE = 0x56484341)                   |
|   0x04: reserved / unknown (8 bytes, written as 0)                |
|   0x0C: count (int32 LE, 0 < count < 0x40000)                     |
|   0x10: names_length (uint32 LE)                                  |
+-------------------------------------------------------------------+
| Index Table (count * 16 bytes, starting at 0x14):                 |
|   Entry 0: offset (u32), size (u32), reserved (8 bytes)           |
|   Entry 1: offset (u32), size (u32), reserved (8 bytes)           |
|   ...                                                             |
|   Entry count-1: offset (u32), size (u32), reserved (8 bytes)     |
+-------------------------------------------------------------------+
| Names Table (names_length bytes, at 0x14 + count * 0x10):         |
|   count sequential null-terminated C-strings (CP932 / ASCII)      |
+-------------------------------------------------------------------+
| Raw Entry Payloads (at 0x14 + count * 0x10 + names_length):       |
|   Uncompressed bytes referenced by index entries                  |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"ACHV"` (`0x56484341` little-endian). |
| `0x04` | `uint32 LE[2]` | `reserved` | Unused by the reader; written as zeros during creation. |
| `0x0C` | `int32 LE` | `count` | Number of archive entries. Must satisfy `0 < count < 0x40000` (262,144). |
| `0x10` | `uint32 LE` | `names_length` | Byte length of the null-terminated names table following the index table. |

---

## Index Table & Names Table

The index table starts at `0x14` with `0x10`-byte records:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint32 LE` | `offset` | Byte offset from the start of the archive file. |
| `+0x04` | `uint32 LE` | `size` | Uncompressed payload size in bytes. |
| `+0x08` | `uint32 LE[2]` | `reserved` | Unused by the reader; written as zeros during creation. |

Immediately following the index table at `0x14 + count * 0x10` is a contiguous `names_length`-byte buffer containing `count` null-terminated C-strings in the exact order of the index records. Names are decoded as `cp932` (ASCII-compatible Shift-JIS).

---

## Creation Notes

When creating a `DAT/ACHV` archive:

- Entry count must be in `[1, 0x3FFFF]`.
- Each entry name must be non-empty, contain no NUL bytes, and be encodable in `cp932`.
- All reserved header and index fields are zero-filled.
- Payloads are stored raw (uncompressed, unencrypted) immediately after the names table.
- All offsets, payload sizes, and `names_length` must fit in 32-bit unsigned integers (`<= 0xFFFFFFFF`).

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File length must be at least `0x14` bytes.
- `magic` must equal `b"ACHV"`.
- `count` must satisfy `0 < count < 0x40000`.
- `names_offset = 0x14 + count * 0x10` must be `<= file_size`.
- `names_length >= count * 2` (each non-empty null-terminated string requires at least 2 bytes).
- `data_start = names_offset + names_length` must be `<= file_size`.
- For each entry:
  - If `size > 0`, `offset >= data_start` (payload must not overlap header, index, or names table).
  - `offset <= file_size` and `size <= file_size - offset`.
  - Its name string must be null-terminated within the names table and non-empty.
- Any violation raises `CorruptArchiveError`.
