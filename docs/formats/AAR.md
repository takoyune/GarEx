# AliceSoft AAR Format Specification

## Overview

The `AAR` format is a resource archive container used by the **AliceSoft System engine** (`.red` files). It stores a sequential table of null-terminated CP932 entry records immediately after a 12-byte header, with payloads stored either raw or wrapped in a `ZLB\0` zlib container.

- **Developer / Engine**: AliceSoft System engine
- **Tag**: `AAR`
- **Aliases**: `ALICESOFT/AAR`
- **Default Extension**: `.red`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcAAR.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/AliceSoft/ArcAAR.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (12 bytes / 0x0C):                                         |
|   0x00: magic = "AAR\0" (uint32 LE = 0x00524141)                  |
|   0x04: version / reserved (uint32 LE)                            |
|   0x08: count (int32 LE, 0 < count < 0x40000)                     |
+-------------------------------------------------------------------+
| Directory Index Table (starting at 0x0C):                         |
|   Repeated count times:                                           |
|     offset (uint32 LE)                                            |
|     size (uint32 LE)                                              |
|     flags (int32 LE; flags != 1 indicates packed)                 |
|     name (null-terminated C-string, CP932)                        |
+-------------------------------------------------------------------+
| Entry Payloads:                                                   |
|   Raw bytes OR ZLB\0-prefixed zlib container                      |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"AAR\x00"` (`0x00524141` little-endian). |
| `0x04` | `uint32 LE` | `version` | Reserved / version field (written as `0` by this creator). |
| `0x08` | `int32 LE` | `count` | Number of directory entries. Must satisfy `0 < count < 0x40000`. |

---

## Directory Entry Record

Each entry record starts immediately after the previous entry's null terminator:

| Field | Type | Description |
| --- | --- | --- |
| `offset` | `uint32 LE` | Absolute byte offset of the entry payload from start of archive. |
| `size` | `uint32 LE` | Stored payload size in bytes. |
| `flags` | `int32 LE` | Packing flag (`flags == 1` means raw/uncompressed; `flags != 1` means packed). |
| `name` | `cstring` | Null-terminated CP932 filename (backslashes normalized to `/`). |

---

## ZLB Payload Container

When an entry's payload begins with `b"ZLB\x00"`, it is decompressed using zlib:

| Offset (relative to entry) | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `signature` | Must equal `b"ZLB\x00"`. |
| `0x04` | `uint32 LE` | `version` | Container version/flags field (typically `0`). |
| `0x08` | `uint32 LE` | `unpacked_size` | Expected decompressed payload length in bytes. |
| `0x0C` | `uint32 LE` | `packed_size` | Length of the following zlib stream in bytes. |
| `0x10` | `byte[packed_size]` | `data` | Standard zlib-compressed stream. |

> Note: The upstream reference reads `unpacked_size` and `packed_size` from file offsets `0x08` and `0x0C` rather than entry-relative offsets `entry.offset + 0x08` and `entry.offset + 0x0C`. This implementation reads them relative to `entry.offset`.

---

## Creation (Write Support)

The native creator writes standard AAR archives containing raw uncompressed entries (`flags = 1`):

1. Validates entry count (`1 <= count < 0x40000`).
2. Normalizes each path (`\` → `/`, strips leading `/`), rejects empty names or NUL bytes, encodes names in CP932, and enforces the 1024-byte name limit.
3. Enforces `uint32` bounds on header/index size, entry offsets, and entry sizes.
4. Writes the 12-byte header (`AAR\0`, version `0`, `count`), sequential directory records (`flags = 1`), and raw payloads.

---

## Bounds & Validation

- File size must be at least `12` bytes (`0x0C`).
- `magic` must equal `b"AAR\x00"`.
- `count` must satisfy `0 < count < 0x40000` and `0x0C + count * 13 <= file_size`.
- Every entry must have a non-empty null-terminated name within `1024` bytes.
- For every entry: `offset <= file_size`, `size <= file_size - offset`, and for non-empty entries `offset >= index_end` (cannot overlap header/index).
- For `ZLB\0` entries: `size >= 0x10`, `packed_size <= size - 0x10`, `unpacked_size <= DEFAULT_MAX_DECOMPRESS_SIZE`, decompression uses `safe_zlib_decompress()`, and output length must match `unpacked_size`.
- Any violation raises `CorruptArchiveError`.
