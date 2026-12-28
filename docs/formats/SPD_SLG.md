# SLG System Audio Archive (SPD/SLG) Format Specification

## Overview

The `SPD/SLG` format is a flat, uncompressed audio archive used by the **SLG system** engine. Data payloads reside in the main archive file (commonly `.spd`), while the directory table and filenames are stored in a companion `.SPL` index file with the same base name.

- **Developer / Engine**: SLG system
- **Tag**: `SPD/SLG`
- **Aliases**: *(none)*
- **Default Extension**: `.spd` (with companion `.SPL` index file)
- **Hierarchical**: `False`
- **Read/Write**: Read-only (`can_write = False`)
- **Upstream Reference**: [GARbro ArcSPD.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Slg/ArcSPD.cs)

---

## Companion Index File (`.SPL`) Layout

The `.SPD` data archive has no header or signature of its own. All metadata is stored in a sibling file with the same stem and `.SPL` extension. All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+----------------------------------------------------------------------+
| SPL Header (0x20 / 32 bytes):                                        |
|   0x00: signature = "SFP\0" (uint32 LE: 0x00504653)                  |
|   0x04..0x0B: reserved / unknown (8 bytes)                           |
|   0x0C: align (uint32 LE, block multiplier for data offsets)         |
|   0x10..0x1F: reserved / unknown (16 bytes)                          |
+----------------------------------------------------------------------+
| Index Entry Table (starting at 0x20, count * 0x10 bytes):            |
|   Repeated count times (0x10 / 16 bytes per entry):                  |
|     +0x00: name_offset (uint32 LE, offset within .SPL)               |
|     +0x04: size (uint32 LE, entry byte size in archive)              |
|     +0x08: offset_blocks (uint32 LE; offset = offset_blocks * align) |
|     +0x0C: reserved / unused (4 bytes)                               |
+----------------------------------------------------------------------+
| Filename Pool (starting at names_offset = uint32 LE at 0x20):        |
|   Null-terminated Shift-JIS (CP932) strings referenced by name_offset|
+----------------------------------------------------------------------+
```

---

## Header Fields

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `signature` | Must equal `b"SFP\x00"` (`0x00504653` LE). |
| `0x0C` | `uint32 LE` | `align` | Alignment multiplier applied to each entry's `offset_blocks` (`offset = offset_blocks * align`). |
| `0x20` | `uint32 LE` | `names_offset` | First entry's `name_offset`, used to determine the end of the entry table and the entry count. |

The entry count is calculated as:

```text
count = (names_offset - 0x20) // 0x10
```

---

## Index Entry Record

Each record is `16` (`0x10`) bytes starting at offset `0x20` in the `.SPL` file:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `uint32 LE` | `name_offset` | Byte offset into the `.SPL` file pointing to a null-terminated CP932 filename. |
| `0x04` | `uint32 LE` | `size` | Uncompressed payload size in bytes within the data archive. |
| `0x08` | `uint32 LE` | `offset_blocks` | Data offset measured in `align`-byte blocks (`entry.offset = offset_blocks * align`). |
| `0x0C` | `uint32 LE` | `reserved` | Unused by the reader. |

---

## Extraction

Entries are stored uncompressed and unencrypted in the data archive file. Extracting an entry seeks to `entry.offset` and reads `entry.size` bytes directly.

---

## Bounds & Validation

- The opened archive must not have extension `.SPL` (case-insensitive).
- A companion `.SPL` file with the same stem must exist in the same directory.
- The `.SPL` file must be at least `0x24` bytes (`0x20` header + 4-byte first `name_offset`).
- The `.SPL` signature at offset `0x00` must equal `b"SFP\x00"`.
- `align` must be greater than `0`.
- `names_offset` must satisfy `0x20 < names_offset <= spl_size`.
- `count = (names_offset - 0x20) // 0x10` must satisfy `0 < count < 0x40000`.
- For each entry:
  - `name_offset` must be strictly less than `spl_size`.
  - The decoded filename must not be empty or whitespace-only.
  - `offset = offset_blocks * align` and `size` must satisfy `0 <= offset <= archive_size` and `0 <= size <= archive_size - offset`.
- Any violation raises `CorruptArchiveError` in `list_entries` / `read_entry` and returns `False` in `probe`.

---

## Read-Only Rationale

Upstream `ArcSPD.cs` implements read-only parsing (`CanWrite = false`). Because the header contains unknown/reserved bytes (`0x04..0x0B`, `0x10..0x1F`) and per-entry reserved fields (`+0x0C`), `can_write` is `False`.
