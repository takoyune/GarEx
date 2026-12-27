# MAI Archive Format Specification

## Overview

The `MAI` format is an uncompressed resource archive container (`.arc`) with optional single-level directory grouping. It stores a 16-byte header, a fixed-size entry index table, an optional folder table (when `dir_level == 2` and `dir_entries > 0`), and contiguous raw entry payloads.

- **Tag**: `MAI`
- **Aliases**: `MAI/ARC`
- **Default Extension**: `.arc`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcMAI.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/MAI/ArcMAI.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (16 bytes / 0x10):                                         |
|   0x00: magic = "MAI\n" (uint32 LE = 0x0A49414D)                  |
|   0x04: file_size (uint32 LE, must equal total archive length)    |
|   0x08: count (int32 LE, 0 < count <= 0xFFFFF)                    |
|   0x0C: reserved (uint8, written as 0)                            |
|   0x0D: dir_level (uint8; 2 enables folder table)                 |
|   0x0E: dir_entries (uint16 LE)                                   |
+-------------------------------------------------------------------+
| Entry Index Table (starting at 0x10, count * 0x18 bytes):         |
|   Repeated count times:                                           |
|     +0x00: name (char[16], null-terminated CP932)                 |
|     +0x10: offset (uint32 LE)                                     |
|     +0x14: size (uint32 LE)                                       |
+-------------------------------------------------------------------+
| Folder Table (optional, dir_entries * 8 bytes):                   |
|   Present when dir_level == 2 and dir_entries > 0                 |
|   Repeated dir_entries times:                                     |
|     +0x00: name (char[4], null-terminated CP932)                  |
|     +0x04: index (int32 LE, first entry index in folder)          |
+-------------------------------------------------------------------+
| Entry Payloads:                                                   |
|   Raw uncompressed bytes                                          |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"MAI\n"` (`0x0A49414D` little-endian). |
| `0x04` | `uint32 LE` | `file_size` | Total archive size in bytes; must equal actual stream length. |
| `0x08` | `int32 LE` | `count` | Number of file entries (`0 < count <= 0xFFFFF`). |
| `0x0C` | `uint8` | `reserved` | Unused byte (written as `0` by this creator). |
| `0x0D` | `uint8` | `dir_level` | Directory level (`2` enables the trailing folder table). |
| `0x0E` | `uint16 LE` | `dir_entries` | Number of folder records immediately following the entry table. |

---

## Entry & Folder Records

### File Entry Record (`0x18` / 24 bytes)

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[16]` | `name` | Null-terminated CP932 filename (up to 16 bytes). |
| `0x10` | `uint32 LE` | `offset` | Absolute byte offset of payload from start of archive. |
| `0x14` | `uint32 LE` | `size` | Payload size in bytes (uncompressed). |

### Folder Record (`0x08` / 8 bytes)

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `name` | Null-terminated CP932 folder name (up to 4 bytes). |
| `0x04` | `int32 LE` | `index` | Starting entry index assigned to this folder. |

---

## Type Detection

Entry types are classified using the same heuristics as upstream:

- If the archive filename is `mask.arc` (case-insensitive), entries are classified as `image`.
- Otherwise, entries starting with `b"CM"`, `b"AM"`, or `b"BM"` are classified as `image`.
- All other entries fall back to file-extension classification (`image`, `audio`, `script`, or `unknown`).

---

## Creation (Write Support)

The native creator writes uncompressed MAI archives supporting both flat (`dir_level = 0, dir_entries = 0`) and single-level folder layouts (`dir_level = 2`):

1. Validates entry count (`1 <= count <= 0xFFFFF`) and folder count (`<= 0xFFFF`).
2. Rejects nested paths deeper than one folder level, empty names, NUL bytes, non-CP932 names, filenames exceeding 16 bytes, or folder names exceeding 4 bytes.
3. Groups root entries before folder entries so every folder maps to a contiguous slice of entry indices.
4. Enforces `uint32` limits on index size, offsets, and payload sizes, then writes the header, entry table, optional folder table, and raw payloads.

---

## Bounds & Validation

- Stream size must be at least `16` bytes (`0x10`).
- `magic` must equal `b"MAI\n"`.
- `file_size` must exactly match the actual stream length.
- `count` must satisfy `0 < count <= 0xFFFFF`.
- `0x10 + count * 0x18 + dir_entries * 0x08` must not exceed stream length.
- Every folder record's `index` must satisfy `0 <= index <= count`.
- Every entry must have a non-empty filename.
- For every entry: `offset <= file_size`, `size <= file_size - offset`, and for non-empty entries `offset >= index_end` (cannot overlap header, entry table, or folder table).
- Any violation raises `CorruptArchiveError`.
