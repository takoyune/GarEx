# Cadath KAR Format Specification

## Overview

The `KAR` format is a flat resource archive container used by **Cadath** games (`.bin` files). It begins with a 12-byte header followed by a fixed-size directory table of 40-byte records, with raw payloads for general assets and single-byte XOR obfuscation for `.ns6` and `.ns5` scripts.

- **Developer / Engine**: Cadath
- **Tag**: `KAR`
- **Aliases**: `CADATH/KAR`
- **Default Extension**: `.bin`
- **Hierarchical**: No (`IsHierarchic = False`)
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcKAR.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Cadath/ArcKAR.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (12 bytes / 0x0C):                                         |
|   0x00: magic = "KAR\0" (uint32 LE = 0x0052414B)                  |
|   0x04: count (int32 LE, 0 < count < 0x40000)                     |
|   0x08: reserved (uint32 LE)                                      |
+-------------------------------------------------------------------+
| Directory Index Table (starting at 0x0C, count * 0x28 bytes):     |
|   Repeated count times (40 bytes / 0x28 each):                    |
|     +0x00: name (char[0x20], null-padded CP932 C-string)          |
|     +0x20: size (uint32 LE)                                       |
|     +0x24: offset (uint32 LE)                                     |
+-------------------------------------------------------------------+
| Entry Payloads:                                                   |
|   Raw bytes, or single-byte XORed for .ns6 / .ns5 scripts         |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"KAR\x00"` (`0x0052414B` little-endian). |
| `0x04` | `int32 LE` | `count` | Number of directory entries. Must satisfy `0 < count < 0x40000`. |
| `0x08` | `uint32 LE` | `reserved` | Unused / reserved field (written as `0` by this creator). |

---

## Directory Entry Record

Each directory entry is fixed at `40` bytes (`0x28`):

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[32]` | `name` | Null-terminated, zero-padded CP932 filename (max 32 bytes). |
| `0x20` | `uint32 LE` | `size` | Payload size in bytes. |
| `0x24` | `uint32 LE` | `offset` | Absolute byte offset of the entry payload from start of archive. |

---

## Payload Obfuscation

Payloads are stored uncompressed. Two script extensions use a symmetric single-byte XOR key derived from the entry's byte size:

| Extension (case-insensitive) | XOR Key |
| --- | --- |
| `.ns6` | `(size // 7) & 0xFF` |
| `.ns5` | `(size // 13) & 0xFF` |
| All other extensions | None (raw bytes) |

---

## Creation (Write Support)

The native creator builds valid KAR archives:

1. Validates entry count (`1 <= count < 0x40000`).
2. Normalizes each path (`\` → `/`, strips leading `/`), rejects empty names or NUL bytes, encodes names in CP932, and enforces the 32-byte (`0x20`) field limit.
3. Enforces `uint32` bounds on header/index size, entry offsets, and entry sizes.
4. Applies the symmetric XOR transform to `.ns6` and `.ns5` payloads.
5. Writes the 12-byte header (`KAR\0`, `count`, `0`), the fixed-size 40-byte directory records, and the entry payloads.

---

## Bounds & Validation

- File size must be at least `12` bytes (`0x0C`).
- `magic` must equal `b"KAR\x00"`.
- `count` must satisfy `0 < count < 0x40000` and `0x0C + count * 0x28 <= file_size`.
- Every entry must have a non-empty CP932-decodable filename within the 32-byte field.
- For every entry: `offset <= file_size`, `size <= file_size - offset`, and for non-empty entries `offset >= index_end` (cannot overlap header/index).
- Any violation raises `CorruptArchiveError`.
