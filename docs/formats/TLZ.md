# Otemoto Resource Archive (`TLZ` / `TLZ1`) Specification

## Overview

The `TLZ` (`TLZ1`) format is a flat resource archive container used by **Otemoto** (`.tlz`). It stores a 16-byte (`0x10`) header pointing to a variable-length directory table of named entries whose payloads are either stored raw or compressed with Okumura 1989 LZSS.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Otemoto/ArcTLZ.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Otemoto/ArcTLZ.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (0x10 / 16 bytes at 0x00):                           |
| - Magic Signature: "TLZ1" (4 bytes)                         |
| - Index Offset (uint32 LE, at +0x04)                        |
| - Reserved (uint32 LE, at +0x08, ignored on read / 0 write) |
| - Entry Count (int32 LE, at +0x0C)                          |
+-------------------------------------------------------------+
| Entry Payloads (arbitrary offsets, typically at 0x10)       |
|   Raw or Okumura 1989 LZSS compressed streams               |
+-------------------------------------------------------------+
| Index Table (starting at index_offset):                     |
|   Variable-length records, repeated `count` times           |
+-------------------------------------------------------------+
```

The reader supports the index table at any valid offset satisfying `0x10 <= index_offset < file_size` (including immediately after the header or after all payloads).

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature: `TLZ1` (`0x315A4C54` LE). |
| `0x04` | 4 | `uint32` | Absolute byte offset of the directory index table (`index_offset`). |
| `0x08` | 4 | `uint32` | Reserved / unused header field (zero-filled on write). |
| `0x0C` | 4 | `int32` | Number of archive entries (`count`). Must satisfy `0 < count < 0x40000`. |

---

## Index Entry Layout

Each directory record is variable length (`0x10 + name_length` bytes):

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Uncompressed payload size in bytes (`unpacked_size`). |
| `0x04` | 4 | `uint32` | Stored/compressed payload size in bytes (`packed_size`). |
| `0x08` | 4 | `uint32` | Absolute byte offset of entry payload in archive. |
| `0x0C` | 4 | `uint32` | Length of filename field in bytes (`name_length`). Must satisfy `1 <= name_length <= 0x100`. |
| `0x10` | `name_length` | `byte[]` | CP932/ASCII filename (truncated at first NUL byte if present). |

---

## Compression & Entry Types

- When `unpacked_size == packed_size`, the entry payload is stored uncompressed (`packed_size = None` on the returned `Entry`).
- When `unpacked_size != packed_size`, the entry payload is compressed with **Okumura 1989 LZSS** using standard parameters:
  - Sliding window ring buffer size: `0x1000` (4096 bytes)
  - Initial write position: `0xFEE`
  - Initial ring buffer fill byte: `0x00`
- Recognized contained types:
  - `.bmp` → `image`
  - `.scr`, `.snr` → `script`
  - Other extensions → empty type string

---

## Validation Rules

1. `file_size >= 0x10`.
2. Signature at `0x00..0x04` must equal `b"TLZ1"`.
3. `0 < count < 0x40000`.
4. `0x10 <= index_offset < file_size`.
5. Every entry record header (`0x10` bytes) must lie completely within `file_size`.
6. Every entry payload must satisfy `offset <= file_size` and `packed_size <= file_size - offset`, and non-empty payloads must satisfy `offset >= 0x10`.
7. Every entry `name_length` must satisfy `1 <= name_length <= 0x100` and lie completely within `file_size`.
8. Every entry's decoded CP932 filename must be non-empty.
9. For compressed entries, decompressed output length must equal `unpacked_size`.

---

## Writing (`TLZ1`)

Creation writes uncompressed `TLZ1` archives (`unpacked_size == packed_size`):
- Requires `0 < count < 0x40000`.
- Each entry filename is derived from the basename of the input path, encoded in CP932, and must have encoded length in `1..0x100`.
- Payloads are written contiguously starting at `0x10`, followed immediately by the variable-length index table at `index_offset = 0x10 + sum(sizes)`.
- The reserved header field at `0x08` is zero-filled.
