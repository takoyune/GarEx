# Lambda DAT/CLS (.dat) Format Specification

## Overview

The `DAT/CLS` format is a flat, uncompressed resource archive container used by the **Lambda engine**. It begins with a `CLS_FILELINK` header containing the entry count and index table offset, followed by fixed-size 64-byte index records and raw entry payloads.

- **Developer / Engine**: Lambda
- **Tag**: `DAT/CLS`
- **Aliases**: `LAMBDA/CLS`
- **Default Extensions**: `.dat`
- **Read/Write**: Read/Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcCLS.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Lambda/ArcCLS.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (minimum 28 bytes, 0x1C; created archives use 0x20):       |
|   0x00: magic = "CLS_" (uint32 LE = 0x5F534C43)                   |
|   0x04: sub_magic = "FILELINK" (8 ASCII bytes)                    |
|   0x0C: unknown / reserved (4 bytes, written as 0)                |
|   0x10: count (int32 LE, 0 < count < 0x40000)                     |
|   0x14: unknown / reserved (4 bytes, written as 0)                |
|   0x18: index_offset (uint32 LE)                                  |
+-------------------------------------------------------------------+
| Index Table (count * 64 bytes, starting at index_offset):         |
|   Entry 0: name[0x28], reserved (4), offset (u32), size (u32),    |
|            reserved (12)                                          |
|   ...                                                             |
|   Entry count-1                                                   |
+-------------------------------------------------------------------+
| Raw Entry Payloads:                                               |
|   Uncompressed bytes referenced by each index entry               |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"CLS_"` (`0x5F534C43` little-endian). |
| `0x04` | `char[8]` | `sub_magic` | Must equal `b"FILELINK"`. |
| `0x0C` | `uint32 LE` | `reserved0` | Unused by the reader; written as zero during creation. |
| `0x10` | `int32 LE` | `count` | Number of archive entries. Must satisfy `0 < count < 0x40000` (262,144). |
| `0x14` | `uint32 LE` | `reserved1` | Unused by the reader; written as zero during creation. |
| `0x18` | `uint32 LE` | `index_offset` | Byte offset to the start of the index table. |

When creating new archives, the header is zero-padded to `0x20` bytes and `index_offset` is set to `0x20`.

---

## Index Table

The index table starts at `index_offset` and consists of `count` records, each `0x40` (64) bytes long:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `char[0x28]` | `name` | Null-terminated / zero-padded CP932 filename (up to 40 bytes). |
| `+0x28` | `uint32 LE` | `reserved0` | Unused by the reader; written as zero during creation. |
| `+0x2C` | `uint32 LE` | `offset` | Byte offset of the payload from the start of the archive file. |
| `+0x30` | `uint32 LE` | `size` | Uncompressed payload size in bytes. |
| `+0x34` | `byte[12]` | `reserved1` | Unused by the reader; written as zeros during creation. |

---

## Content Type Detection

Following the upstream `DetectFileTypes` logic:

- Entries beginning with `CLS_TEXFILE` (11 bytes) are classified as `image`.
- Otherwise, common binary signatures (PNG, BMP, DDS, GIF, JPEG, Ogg, WAV/RIFF) are checked, falling back to filename extension classification.

---

## Creation Notes

When creating a `DAT/CLS` archive:

- Entry count must be in `[1, 0x3FFFF]`.
- Each entry name must be non-empty, contain no NUL bytes, be encodable in `cp932`, and fit within `0x28` (40) bytes.
- All reserved header and index fields are zero-filled.
- Payloads are stored raw (uncompressed, unencrypted) immediately after the index table.
- All offsets and sizes must fit in 32-bit unsigned integers (`<= 0xFFFFFFFF`).

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File length must be at least `0x1C` bytes.
- `magic` must equal `b"CLS_"` and `sub_magic` must equal `b"FILELINK"`.
- `count` must satisfy `0 < count < 0x40000`.
- `index_offset >= 0x1C` (must not overlap the header).
- `index_offset + count * 0x40 <= file_size`.
- For each entry:
  - Its name must be non-empty after stripping from the first NUL byte.
  - `offset <= file_size` and `size <= file_size - offset`.
  - If `size > 0`, `offset >= 0x1C` and `[offset, offset + size)` must not overlap `[index_offset, index_offset + count * 0x40)`.
- Any violation raises `CorruptArchiveError`.
