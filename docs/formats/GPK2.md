# GPK2 Archive Format Specification

## Overview

The `GPK2` format is a simple, uncompressed resource archive container with a flat directory of fixed-length CP932 filenames stored in a trailing index table.

- **Tag**: `GPK2`
- **Aliases**: `GPK2/ARC`
- **Default Extensions**: `.gpk2` (upstream allows extensionless archives)
- **Read/Write**: Read and write (`can_write = True` in GarEx native backend)
- **Upstream Reference**: [GARbro ArcGPK2.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Gpk2/ArcGPK2.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
|   0x00: magic = "GPK2" (uint32 LE = 0x324B5047)             |
|   0x04: index_offset (uint32 LE)                            |
+-------------------------------------------------------------+
| Raw Entry Payloads (contiguous in created archives):        |
|   Uncompressed bytes starting at 0x08                       |
+-------------------------------------------------------------+
| Index Table (starting at index_offset):                     |
|   +0x00: count (int32 LE, 0 < count < 0x40000)              |
|   +0x04: Entry[count] (0x88 bytes each)                     |
+-------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"GPK2"` (`0x324B5047` little-endian). |
| `0x04` | `uint32 LE` | `index_offset` | Byte offset from the start of the archive to the index table. |

---

## Index Table & Entries

The index table starts at `index_offset` with a signed 32-bit entry count:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `int32 LE` | `count` | Number of entries. Must satisfy `0 < count < 0x40000` (262,144). |

Immediately following `count` (at `index_offset + 4`) are `count` fixed-size entry records of `0x88` (136) bytes each:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint32 LE` | `offset` | Byte offset of the entry payload from the start of the file. |
| `+0x04` | `uint32 LE` | `size` | Uncompressed payload size in bytes. |
| `+0x08` | `char[0x80]` | `name` | Null-terminated CP932 (Shift-JIS) filename, zero-padded to 128 bytes. |

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File length must be at least `8` bytes (header size).
- `magic` must equal `b"GPK2"`.
- `index_offset` must satisfy `8 <= index_offset < file_size` and `index_offset + 4 <= file_size`.
- `count` must satisfy `0 < count < 0x40000`.
- `index_offset + 4 + count * 0x88 <= file_size`.
- For each entry:
  - If `size > 0`, `offset >= 8` (must not overlap header).
  - `offset + size <= file_size`.
- Any violation raises `CorruptArchiveError` during `list_entries` or `read_entry`.

When writing (`create`):
- At least one entry is required and entry count must be `< 0x40000`.
- Encoded CP932 entry names must fit within `0x80` (128) bytes.
- Offsets, sizes, and `index_offset` must fit within unsigned 32-bit integers (`<= 0xFFFFFFFF`).
