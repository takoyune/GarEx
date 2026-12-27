# Cherry Soft DAT/CHERRY (MYK0) Format Specification

## Overview

The `DAT/CHERRY` format is a flat, uncompressed resource archive container used by **Cherry Soft**. It consists of a 16-byte header (`MYK0` or `CHE0` followed by `0x1A30`), contiguous raw entry payloads starting immediately at offset `0x10`, and a trailing index table of fixed 16-byte entry records.

- **Developer**: Cherry Soft
- **Tag**: `DAT/CHERRY`
- **Aliases**: `MYK0`, `CHERRY/MYK`
- **Default Extensions**: `.dat`
- **Read/Write**: Read/Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcMyk.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Cherry/ArcMyk.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (16 bytes, 0x10):                                          |
|   0x00: magic = "MYK0" (0x304B594D) or "CHE0" (0x30454843)        |
|   0x04: sig4 = 0x1A30 (uint16 LE, ASCII "0\x1a")                  |
|   0x06: reserved (uint16 LE, written as 0)                        |
|   0x08: count (uint16 LE, 0 < count < 0x10000)                    |
|   0x0A: index_offset (uint32 LE)                                  |
|   0x0E: reserved (uint16 LE, written as 0)                        |
+-------------------------------------------------------------------+
| Raw Entry Payloads (starting at 0x10):                            |
|   Entry 0 payload bytes (entry_0.size bytes)                      |
|   Entry 1 payload bytes (entry_1.size bytes)                      |
|   ...                                                             |
|   Entry count-1 payload bytes (entry_{count-1}.size bytes)        |
+-------------------------------------------------------------------+
| Index Table (count * 16 bytes, at index_offset):                  |
|   Entry 0: name (12 bytes, NUL-padded cp932), size (uint32 LE)    |
|   Entry 1: name (12 bytes, NUL-padded cp932), size (uint32 LE)    |
|   ...                                                             |
|   Entry count-1: name (12 bytes), size (uint32 LE)                |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"MYK0"` (`0x304B594D` LE) or `b"CHE0"` (`0x30454843` LE). |
| `0x04` | `uint16 LE` | `sig4` | Must equal `0x1A30` (ASCII `'0'`, `0x1A`). |
| `0x06` | `uint16 LE` | `reserved` | Unused by the reader; written as `0` during creation. |
| `0x08` | `uint16 LE` | `count` | Number of archive entries (`1..65535`). |
| `0x0A` | `uint32 LE` | `index_offset` | Byte offset to the trailing index table from the start of the file. |
| `0x0E` | `uint16 LE` | `reserved` | Unused by the reader; written as `0` during creation. |

---

## Index Table & Entry Placement

The index table begins at `index_offset` and contains `count` sequential `0x10`-byte records:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `char[12]` | `name` | Fixed-width null-padded/null-terminated filename decoded as `cp932`. |
| `+0x0C` | `uint32 LE` | `size` | Uncompressed payload size in bytes. |

Entry offsets are implicit: entry `0` starts at `0x10`, and each subsequent entry starts immediately after the previous entry (`offset[i] = offset[i - 1] + size[i - 1]`).

---

## Creation Notes

When creating a `DAT/CHERRY` archive:

- Always writes the canonical `b"MYK0"` magic with `sig4 = 0x1A30` and zeroed reserved fields.
- Entry count must be in `[1, 65535]`.
- Each entry name must be non-empty, contain no NUL bytes, be encodable in `cp932`, and fit within 12 bytes (padded with trailing `\x00` bytes).
- Payloads are stored raw (uncompressed, unencrypted) contiguously starting at `0x10`.
- The index table is written immediately after the last payload (`index_offset = 0x10 + total_payload_size`).
- All payload sizes and `index_offset` must fit in 32-bit unsigned integers (`<= 0xFFFFFFFF`).

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File length must be at least `0x10` bytes.
- `magic` must equal `b"MYK0"` or `b"CHE0"`.
- `sig4` at offset `0x04` must equal `0x1A30`.
- `count` must satisfy `0 < count < 0x10000`.
- `index_offset` must satisfy `0x10 <= index_offset < file_size`.
- `index_size = count * 0x10` must satisfy `index_size <= file_size - index_offset`.
- For each entry:
  - Decoded filename (before the first `\x00`) must be non-empty.
  - `offset <= file_size` and `size <= file_size - offset`.
  - If `size > 0`, `size <= index_offset - offset` (payload must not overlap the index table).
- Any violation raises `CorruptArchiveError`.
