# Wild Bug WBP (.wbp) Format Specification

## Overview

The `WBP` format is a hierarchical resource archive container used by **Wild Bug's** engine. Archives begin with the ASCII header signature `ARCFORM<v> WBUG ` where `<v>` is the format version digit (`2`, `3`, or `4`). Versions 2 and 3 store a sequential variable-length index table; version 4 uses two 256-entry hash-bucket pointer tables for directory names and resource entries, verified with an 8-bit additive byte checksum.

- **Engine**: Wild Bug's engine
- **Tag**: `WBP`
- **Aliases**: `WILDBUG/WBP`, `ARCF`
- **Default Extension**: `.wbp`
- **Read/Write**: Read/Write (`can_write = True`; writes version 3 archives)
- **Upstream Reference**: [GARbro ArcWBP.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/WildBug/ArcWBP.cs)

---

## Binary Layout

### Common Header (`0x20` bytes)

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[7]` | `prefix` | Must equal `b"ARCFORM"`. |
| `0x07` | `uint8` | `version` | ASCII digit `'2'`, `'3'`, or `'4'`. |
| `0x08` | `char[6]` | `signature` | Must equal `b" WBUG "`. |
| `0x0E` | `uint8[2]` | `reserved` | Padding/flags; ignored on read and written as `\x00\x00`. |
| `0x10` | `int32 LE` | `count` | Number of archive entries (`0 < count < 0x40000`). |
| `0x14` | `uint32 LE` | `index_offset` | Byte offset to the index table. |
| `0x18` | `uint32 LE` | `index_size` | Size of the index region in bytes. |
| `0x1C` | `uint32 LE` | `data_offset` | Byte offset where entry payloads begin. |

---

### Version 2 / Version 3 Index Table

Starting at `index_offset`, `count` variable-length records follow sequentially:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint32 LE` | `offset` | Absolute byte offset of the entry payload. |
| `+0x04` | `uint32 LE` | `size` | Payload size in bytes. |
| `+0x08` | `uint8` | `flags` | Unknown/reserved byte; written as `0`. |
| `+0x09` | `uint8` | `name_length` | Length of the following filename in bytes (`1..255`). |
| `+0x0A` | `uint8[10]` | `unknown` | Reserved bytes; written as zeros. |
| `+0x14` | `char[name_length]` | `name` | CP932-encoded entry path (may contain `\` separators). |

After each record, the cursor advances by `0x14 + name_length` bytes.

---

### Version 4 Hash-Bucket Tables

Version 4 extends the header with two 256-entry `uint32 LE` offset tables:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x20` | `uint32 LE` | `reserved_v4` | Reserved header field. |
| `0x24` | `uint32[0x100]` | `dir_names` | Bucket start offsets for directory records (1024 bytes). |
| `0x424` | `uint32[0x100]` | `res_names` | Bucket start offsets for resource records (1024 bytes). |

#### Directory Record (in `dir_names[i]` bucket)

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint8` | `hash` | Must equal bucket index `i` (otherwise bucket ends). |
| `+0x01` | `uint8` | `name_length` | Byte length of the directory name. |
| `+0x02` | `uint16 LE` | `dir_id` | Directory identifier referenced by resource records. |
| `+0x04` | `uint8[name_length]` | `dir_name` | CP932 directory name; leading `\` stripped. |
| `+0x04 + name_length` | `uint8` | `terminator` | Single terminator byte (typically `0x00`). |

Checksum rule: `sum(dir_name) & 0xFF == hash`. Cursor advances by `5 + name_length`.

#### Resource Record (in `res_names[i]` bucket)

Walked while `res_offset < index_offset + index_size`:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint8` | `hash` | Must equal bucket index `i` (otherwise bucket ends). |
| `+0x01` | `uint8` | `name_length` | Byte length of the resource filename. |
| `+0x02` | `uint16 LE` | `dir_id` | Key into the directory table built from `dir_names`. |
| `+0x04` | `uint32 LE` | `offset` | Absolute byte offset of the entry payload. |
| `+0x08` | `uint32 LE` | `size` | Payload size in bytes. |
| `+0x0C` | `uint8[8]` | `unknown` | Reserved bytes. |
| `+0x14` | `uint8[name_length]` | `file_name` | CP932 filename appended to `dir_table[dir_id]`. |

Checksum rule: `sum(file_name) & 0xFF == hash`. Cursor advances by `(0x18 + name_length) & ~3` (4-byte aligned).

---

## Archive Creation

The native writer emits **version 3** (`ARCFORM3 WBUG \x00\x00`) archives:

1. Entry count must satisfy `0 < count < 0x40000`.
2. Each relative path is normalized to `\` separators and encoded as CP932 (`1..255` bytes).
3. Header sets `index_offset = 0x20`, `index_size = sum(0x14 + len(raw_name))`, and `data_offset = index_offset + index_size`.
4. All offsets, sizes, and totals must fit within unsigned 32-bit integers (`<= 0xFFFFFFFF`).
5. Entry payloads are written raw (uncompressed, unencrypted) in order.

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File size must be at least `0x20` bytes (and at least `0x824` bytes for version 4).
- Magic must match `b"ARCFORM"`, version digit `'2'..'4'`, and suffix `b" WBUG "`.
- `count` must satisfy `0 < count < 0x40000`.
- `data_offset >= index_offset` and `data_offset <= file_size`.
- `index_offset <= file_size` and `index_size <= file_size - index_offset`.
- Every V3 entry name must be non-empty and fit within the file.
- Every V4 directory and resource record must fit within bounds, pass the 8-bit additive checksum, and resolve a valid `dir_id` in `dir_table`.
- Every entry must satisfy `0 <= offset <= file_size` and `size <= file_size - offset`.
- Any violation raises `CorruptArchiveError` during `list_entries` or `read_entry`.
