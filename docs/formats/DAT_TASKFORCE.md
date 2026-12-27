# Taskforce DAT/TASKFORCE (.dat) Format Specification

## Overview

The `DAT/TASKFORCE` format is a hierarchical resource archive container used by the **Taskforce engine**. It begins with an 8-byte ASCII signature (`tskforce`) and an entry count, followed by fixed-size 268-byte index records and either raw or Okumura 1989 LZSS-compressed entry payloads.

- **Developer / Engine**: Taskforce
- **Tag**: `DAT/TASKFORCE`
- **Aliases**: `TASKFORCE`, `TSKF`
- **Default Extensions**: `.dat`
- **Hierarchical**: Yes (`\` normalized to `/`)
- **Compression**: Optional Okumura 1989 LZSS per entry (active when `unpacked_size != packed_size`)
- **Read/Write**: Read/Write (`can_write = True`; writer stores uncompressed entries)
- **Upstream Reference**: [GARbro ArcDAT.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Taskforce/ArcDAT.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (12 bytes, 0x0C):                                          |
|   0x00: magic = "tskf" (uint32 LE = 0x666B7374)                   |
|   0x04: sub_magic = "orce" (4 ASCII bytes)                        |
|   0x08: count (int32 LE, 0 < count < 0x40000)                     |
+-------------------------------------------------------------------+
| Index Table (count * 268 bytes, starting at 0x0C):                |
|   Entry 0: name[0x100], offset (u32), unpacked_size (u32),        |
|            packed_size (u32)                                      |
|   ...                                                             |
|   Entry count-1                                                   |
+-------------------------------------------------------------------+
| Entry Payloads:                                                   |
|   Raw or LZSS-compressed bytes referenced by each index entry     |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"tskf"` (`0x666B7374` little-endian). |
| `0x04` | `char[4]` | `sub_magic` | Must equal `b"orce"`. |
| `0x08` | `int32 LE` | `count` | Number of archive entries. Must satisfy `0 < count < 0x40000` (262,144). |

---

## Index Table

The index table starts at offset `0x0C` and consists of `count` records, each `0x10C` (268) bytes long:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `char[0x100]` | `name` | Null-terminated / zero-padded CP932 path (up to 256 bytes). |
| `+0x100` | `uint32 LE` | `offset` | Byte offset of the payload from the start of the archive file. |
| `+0x104` | `uint32 LE` | `unpacked_size` | Uncompressed payload size in bytes. |
| `+0x108` | `uint32 LE` | `packed_size` | Stored payload size in bytes inside the archive. |

---

## Compression

Compression is determined per entry:

- If `unpacked_size == packed_size`, the payload is stored raw (uncompressed).
- If `unpacked_size != packed_size`, the payload is compressed with standard Okumura 1989 LZSS:
  - Ring buffer size: `0x1000` (4096 bytes)
  - Initial write position: `0xFEE`
  - Initial buffer fill: `0x00`

---

## Creation Notes

When creating a `DAT/TASKFORCE` archive:

- Entry count must be in `[1, 0x3FFFF]`.
- Each entry name must be non-empty, contain no NUL bytes, be encodable in `cp932`, and fit within `0x100` (256) bytes.
- Path separators are normalized to `/`.
- Payloads are stored uncompressed (`unpacked_size == packed_size`), immediately following the index table.
- All offsets and sizes must fit in 32-bit unsigned integers (`<= 0xFFFFFFFF`).

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File length must be at least `0x0C` bytes.
- `magic` must equal `b"tskf"` and `sub_magic` must equal `b"orce"`.
- `count` must satisfy `0 < count < 0x40000`.
- `0x0C + count * 0x10C <= file_size`.
- For each entry:
  - Its name must be non-empty after stripping from the first NUL byte.
  - `offset <= file_size` and `packed_size <= file_size - offset`.
  - If `packed_size > 0`, `offset >= 0x0C + count * 0x10C` (must not overlap header or index table).
- When reading a packed entry:
  - `unpacked_size` must not exceed `DEFAULT_MAX_DECOMPRESS_SIZE`.
  - The decompressed output length must equal `unpacked_size`.
- Any violation raises `CorruptArchiveError`.
