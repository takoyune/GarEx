# AliceSoft System 4 ALK (.alk) Format Specification

## Overview

The `ALK` format is a lightweight, uncompressed resource archive container used by **AliceSoft** in the **System 4** engine. It stores an unnamed flat table of `(offset, size)` pairs preceded by the 4-byte ASCII signature `ALK0` and a 32-bit entry count.

- **Engine**: AliceSoft System 4
- **Tag**: `ALK`
- **Aliases**: `ALICESOFT/ALK`, `ALK0`
- **Default Extensions**: `.alk`
- **Read/Write**: Read-only (`can_write = False`)
- **Upstream Reference**: [GARbro ArcALK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/AliceSoft/ArcALK.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------+
| Header (8 bytes):                                           |
|   0x00: magic = "ALK0" (uint32 LE = 0x304B4C41)             |
|   0x04: count (int32 LE, 0 < count < 0x40000)               |
+-------------------------------------------------------------+
| Index Table (count * 8 bytes, starting at 0x08):            |
|   Entry 0: offset (uint32 LE), size (uint32 LE)             |
|   Entry 1: offset (uint32 LE), size (uint32 LE)             |
|   ...                                                       |
|   Entry count-1: offset (uint32 LE), size (uint32 LE)       |
+-------------------------------------------------------------+
| Raw Entry Payloads (starting at 8 + count * 8):             |
|   Uncompressed bytes referenced by non-zero-size entries    |
+-------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"ALK0"` (`0x304B4C41` little-endian). |
| `0x04` | `int32 LE` | `count` | Total number of index slots. Must satisfy `0 < count < 0x40000` (262,144). |

---

## Index Table & Entries

The index table begins immediately after the header at byte offset `0x08` and occupies `count * 8` bytes. Each record has the following structure:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint32 LE` | `offset` | Byte offset from the start of the archive file. |
| `+0x04` | `uint32 LE` | `size` | Uncompressed payload size in bytes. |

### Parsing Rules

1. Slots where `size == 0` are empty placeholders and are skipped during directory enumeration.
2. Entry names are synthesized from the archive file stem and the 0-based slot index `i` (preserving gaps from skipped zero-size slots):
   ```text
   {base_name}#{i:04d}
   ```
3. Data is stored raw (uncompressed, unencrypted).

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File length must be at least `8` bytes (header size).
- `magic` must equal `b"ALK0"`.
- `count` must satisfy `0 < count < 0x40000`.
- `data_start = 8 + count * 8` must be `<= file_size`.
- For every slot with `size > 0`:
  - `offset >= data_start` (entry payload must not overlap the header or index table).
  - `offset + size <= file_size` (entry payload must fit within the archive file).
- Any violation raises `CorruptArchiveError` during `list_entries` or `read_entry`.
