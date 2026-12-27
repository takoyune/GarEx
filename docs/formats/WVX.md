# Tanaka Tatsuhiro WVX/WRC (.wvx, .wrc) Format Specification

## Overview

The `WVX` format is an uncompressed audio archive container used by **Tanaka Tatsuhiro's** engine. It stores a fixed-size header containing the ASCII magic `WVX0`, the total archive file size, and the entry count, followed by a flat directory table of fixed 32-byte records and contiguous raw payloads. Entry sizes are derived from consecutive start offsets (with the final entry extending to EOF).

- **Engine**: Tanaka Tatsuhiro's engine
- **Tag**: `WVX`
- **Aliases**: `WRC`, `TANAKA/WVX`
- **Default Extensions**: `.wvx`, `.wrc`
- **Read/Write**: Read/Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcWRC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcWRC.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------+
| Header (16 bytes, 0x00..0x0F):                              |
|   0x00: magic      = "WVX0" (uint32 LE = 0x30585657)        |
|   0x04: total_size (uint32 LE, must equal file size)        |
|   0x08: count      (int32 LE, 0 < count < 0x40000)          |
|   0x0C: reserved   (uint32 LE, written as 0)                |
+-------------------------------------------------------------+
| Index Table (count * 0x20 bytes, starting at 0x10):         |
|   Entry 0: name[0x1C] (CP932 null-term), offset (uint32 LE) |
|   Entry 1: name[0x1C] (CP932 null-term), offset (uint32 LE) |
|   ...                                                       |
|   Entry count-1: name[0x1C], offset (uint32 LE)             |
+-------------------------------------------------------------+
| Raw Entry Payloads (starting at 0x10 + count * 0x20):       |
|   Uncompressed bytes; entry i spans [offset_i, offset_i+1)  |
|   Last entry spans [offset_{count-1}, total_size)           |
+-------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"WVX0"` (`0x30585657` little-endian). |
| `0x04` | `uint32 LE` | `total_size` | Total archive size in bytes. Must equal the actual file length. |
| `0x08` | `int32 LE` | `count` | Number of directory entries. Must satisfy `0 < count < 0x40000` (262,144). |
| `0x0C` | `uint32 LE` | `reserved` | Unused header field; ignored on read and written as `0` on create. |

---

## Index Table & Entries

The index table begins at byte offset `0x10` and occupies `count * 0x20` bytes. Each record is 32 bytes:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `char[0x1C]` | `name` | Null-terminated CP932 (Shift-JIS) filename, up to 28 bytes. |
| `+0x1C` | `uint32 LE` | `offset` | Absolute byte offset of the entry payload from the start of the file. |

### Parsing Rules

1. Entry names are decoded as CP932 up to the first `\x00` byte, normalizing `\` separators to `/`.
2. Empty names are rejected.
3. For entry `i`:
   - `next_offset = offset_{i+1}` if `i + 1 < count`, else `file_size`.
   - `size = next_offset - offset_i`.
4. Entry types are inferred from recognized filename extensions and otherwise default to `"audio"`.
5. Entry payloads are stored raw (uncompressed, unencrypted).

---

## Archive Creation

When creating a `WVX0` archive:

1. Entry count must satisfy `0 < count < 0x40000`.
2. Each input filename basename is encoded as CP932 and must be `1..28` bytes long, zero-padded to 28 bytes.
3. All offsets, sizes, and `total_size` must fit within unsigned 32-bit integers (`<= 0xFFFFFFFF`).
4. Header `reserved` field is written as `0`.

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File length must be at least `0x10` (16) bytes.
- `magic` must equal `b"WVX0"`.
- `total_size` must equal `file_size`.
- `count` must satisfy `0 < count < 0x40000`.
- `data_start = 0x10 + count * 0x20` must be `<= file_size`.
- For every entry:
  - Decoded `name` must be non-empty.
  - `offset >= data_start` (payload must not overlap the header or index table).
  - `next_offset >= offset` (offsets must be non-decreasing; prevents unsigned underflow).
  - `next_offset <= file_size` (payload must fit within the archive file).
- Any violation raises `CorruptArchiveError` during `list_entries` or `read_entry`.
