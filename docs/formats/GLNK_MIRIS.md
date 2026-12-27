# Studio Miris GLNK/MIRIS Format Specification

## Overview

The `GLNK/MIRIS` format is an uncompressed flat resource archive container used by **Studio Miris** (Eternity engine). It stores a length-prefixed directory table whose location and size are recorded in an 18-byte header beginning with the 4-byte ASCII signature `GLNK`.

- **Developer / Engine**: Studio Miris (Eternity)
- **Tag**: `GLNK/MIRIS`
- **Aliases**: `GLNK`, `ETERNITY/GLNK`
- **Default Extensions**: `.dat`, `.glk`, `.mlk`, `.slk`, `.gl`, `.ml`, `.sl`, `.ets`, `.etg`, `.etm`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcGLNK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Eternity/ArcGLNK.cs)

---

## Binary Layout

The directory table may appear either immediately after the header (leading index, emitted by this writer) or after the payload data (trailing index, also supported by the reader).

```text
+-------------------------------------------------------------------+
| Header (18 bytes / 0x12):                                         |
|   0x00: magic = "GLNK" (uint32 LE = 0x4B4E4C47)                   |
|   0x04: version (uint16 LE)                                       |
|   0x06: count (int32 LE, 0 < count < 0x40000)                     |
|   0x0A: index_offset (uint32 LE)                                  |
|   0x0E: index_length (int32 LE)                                   |
+-------------------------------------------------------------------+
| Directory Index Table (at index_offset, index_length bytes):      |
|   Repeated count times:                                           |
|     name_length (uint8)                                           |
|     name (name_length bytes, CP932)                               |
|     offset (uint32 LE)                                            |
|     size (uint32 LE)                                              |
|     [if version >= 0x6E: reserved/extra (uint32 LE)]              |
+-------------------------------------------------------------------+
| Raw Entry Payloads:                                               |
|   Uncompressed bytes referenced by each entry's (offset, size)    |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"GLNK"` (`0x4B4E4C47` little-endian). |
| `0x04` | `uint16 LE` | `version` | Archive format version. Versions `< 0x6E` use an 8-byte metadata tail per entry; versions `>= 0x6E` use a 12-byte metadata tail. |
| `0x06` | `int32 LE` | `count` | Number of directory entries. Must satisfy `0 < count < 0x40000`. |
| `0x0A` | `uint32 LE` | `index_offset` | Byte offset from the start of the file to the directory index table. |
| `0x0E` | `int32 LE` | `index_length` | Total length in bytes of the directory index table. |

---

## Directory Entry Record

Each record in the index table is variable-length:

| Field | Type | Description |
| --- | --- | --- |
| `name_length` | `uint8` | Length of the entry name in bytes (`1..255`). |
| `name` | `char[name_length]` | CP932-encoded entry filename (backslashes normalized to `/`). |
| `offset` | `uint32 LE` | Absolute byte offset of the entry payload from start of archive. |
| `size` | `uint32 LE` | Uncompressed payload size in bytes. |
| `extra` | `uint32 LE` | Present only when `version >= 0x6E` (written as `0`). |

---

## Creation (Write Support)

The native creator writes version `0x6E` archives using a leading index layout:

1. Validates entry count (`1 <= count < 0x40000`).
2. Normalizes each path (`\` → `/`, strips leading `/`), rejects empty names or NUL bytes, encodes names in CP932, and enforces the 255-byte `uint8` name length limit.
3. Enforces `int32` limit on `index_length` and `uint32` limits on all entry sizes and offsets.
4. Writes the 18-byte header, the contiguous directory table (12-byte entry tails with `extra = 0`), and the raw entry payloads in order.

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File size must be at least `18` bytes (`0x12`).
- `magic` must equal `b"GLNK"`.
- `count` must satisfy `0 < count < 0x40000`.
- `index_offset >= 0x12`, `index_length > 0`, and `index_offset + index_length <= file_size`.
- Every entry must fit completely inside `index_length`, have `name_length > 0`, and not truncate before reading its metadata tail.
- For every entry: `offset <= file_size` and `size <= file_size - offset`.
- For non-empty entries (`size > 0`):
  - `offset >= 0x12` (cannot overlap header).
  - Payload range `[offset, offset + size)` must not overlap `[index_offset, index_offset + index_length)`.
- Any violation raises `CorruptArchiveError`.
