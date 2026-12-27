# Bishop PK/BISHOP Format Specification

## Overview

The `PK/BISHOP` format is an uncompressed flat resource archive container used by **Bishop**. It stores a fixed-size directory table immediately following a 12-byte header that begins with the 4-byte signature `\x8C\x8EPK` (`0x4B508E8C` little-endian).

- **Developer / Engine**: Bishop
- **Tag**: `PK/BISHOP`
- **Aliases**: `BISHOP/PK`
- **Default Extensions**: `.pk`
- **Hierarchical**: No (`IsHierarchic = false`)
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcPK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Bishop/ArcPK.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (12 bytes / 0x0C):                                         |
|   0x00: magic = b"\x8c\x8ePK" (uint32 LE = 0x4B508E8C)            |
|   0x04: count (int32 LE, 0 < count < 0x40000)                     |
|   0x08: reserved (uint32 LE, skipped on read; 0 on write)         |
+-------------------------------------------------------------------+
| Directory Index Table (starts at 0x0C, count * 0x230 bytes):      |
|   Repeated count times (560 bytes / 0x230 per entry):             |
|     +0x000: name (512 bytes / 0x200, NUL-terminated CP932)        |
|     +0x200: reserved (4 bytes, skipped on read; 0 on write)       |
|     +0x204: offset (uint32 LE)                                    |
|     +0x208: size (uint32 LE)                                      |
|     +0x20C: reserved (36 bytes / 0x24, skipped on read; 0 on write)|
+-------------------------------------------------------------------+
| Raw Entry Payloads:                                               |
|   Uncompressed bytes referenced by each entry's (offset, size)    |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `bytes[4]` | `magic` | Must equal `b"\x8c\x8ePK"` (`0x4B508E8C` little-endian). |
| `0x04` | `int32 LE` | `count` | Number of directory entries. Must satisfy `0 < count < 0x40000`. |
| `0x08` | `uint32 LE` | `reserved` | Ignored on read; written as `0`. |

---

## Directory Entry Record

Each directory record is fixed-length at `0x230` (560) bytes (`0x204 + 0x2C`):

| Relative Offset | Size | Type | Field | Description |
| --- | --- | --- | --- | --- |
| `0x000` | `0x200` (512) | `char[512]` | `name` | NUL-terminated CP932-encoded entry filename (backslashes normalized to `/`). |
| `0x200` | `0x04` (4) | `bytes[4]` | `reserved_pre` | Ignored on read; written as zeros. |
| `0x204` | `0x04` (4) | `uint32 LE` | `offset` | Absolute byte offset of the entry payload from start of archive. |
| `0x208` | `0x04` (4) | `uint32 LE` | `size` | Uncompressed payload size in bytes. |
| `0x20C` | `0x24` (36) | `bytes[36]` | `reserved_post` | Ignored on read; written as zeros. |

---

## Creation (Write Support)

The native creator writes uncompressed `PK/BISHOP` archives:

1. Validates entry count (`1 <= count < 0x40000`).
2. Normalizes each path (`\` → `/`, strips leading `/`), rejects empty names or NUL bytes, encodes names in CP932, and enforces a maximum of `511` encoded bytes so the 512-byte field remains NUL-terminated.
3. Enforces `uint32` limits on all entry sizes, index end, and payload offsets.
4. Writes the 12-byte header (`magic`, `count`, `0`), the contiguous fixed-width directory table (`0x230` bytes per entry), and the raw entry payloads in order.

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File size must be at least `12` bytes (`0x0C`).
- `magic` must equal `b"\x8c\x8ePK"`.
- `count` must satisfy `0 < count < 0x40000`.
- Total directory size `0x0C + count * 0x230` must not exceed `file_size`.
- Every entry name must be non-empty after trimming at the first NUL byte.
- For every entry: `offset <= file_size` and `size <= file_size - offset`.
- For non-empty entries (`size > 0`): `offset >= 0x0C + count * 0x230` (cannot overlap header or directory index table).
- Any violation raises `CorruptArchiveError`.
