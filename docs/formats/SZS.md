# SLG SZS Format Specification

## Overview

The `SZS` format is a hierarchical resource archive used by the **SLG system** (`.szs` files). It consists of a 16-byte header, a fixed-stride directory table of 272-byte entries, and raw entry payloads obfuscated with a constant byte-wise `XOR 0x90` cipher.

- **Developer / Engine**: SLG system
- **Tag**: `SZS`
- **Aliases**: `SZS1`, `SLG/SZS`
- **Default Extension**: `.szs`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcSZS.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Slg/ArcSZS.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (16 bytes / 0x10):                                         |
|   0x00: magic = "SZS1" (uint32 LE = 0x31535A53)                   |
|   0x04: version digit (ASCII '0'..'9')                            |
|   0x05: marker = "0__" (3 bytes ASCII)                            |
|   0x08: reserved (uint32 LE)                                      |
|   0x0C: count (int32 LE, 0 < count < 0x40000)                     |
+-------------------------------------------------------------------+
| Directory Index Table (starting at 0x10, count * 0x110 bytes):    |
|   Repeated count times:                                           |
|     +0x000: name (256 bytes, null-terminated CP932; ';' -> '/')   |
|     +0x100: offset (int64 LE)                                     |
|     +0x108: size (uint32 LE)                                      |
|     +0x10C: reserved (uint32 LE)                                  |
+-------------------------------------------------------------------+
| Entry Payloads:                                                   |
|   Each byte XORed with 0x90                                       |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"SZS1"` (`0x31535A53` little-endian). |
| `0x04` | `uint8` | `version` | ASCII digit version byte (`'0'`..`'9'`; written as `'0'`). |
| `0x05` | `char[3]` | `marker` | Must equal `b"0__"`. |
| `0x08` | `uint32 LE` | `reserved` | Reserved header field (written as `0`). |
| `0x0C` | `int32 LE` | `count` | Number of directory entries. Must satisfy `0 < count < 0x40000`. |

---

## Directory Entry Record

Each directory entry is fixed at `0x110` (`272`) bytes:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x000` | `char[256]` | `name` | Null-terminated CP932 path. Path separators are stored as `;` and normalized to `/` when read. |
| `0x100` | `int64 LE` | `offset` | Absolute byte offset of the entry payload from the start of the archive. |
| `0x108` | `uint32 LE` | `size` | Payload size in bytes. |
| `0x10C` | `uint32 LE` | `reserved` | Reserved / padding field (written as `0`). |

---

## Payload Obfuscation

Every entry payload is stored obfuscated with a single-byte XOR key `0x90`:

```text
decoded_byte = stored_byte ^ 0x90
stored_byte  = decoded_byte ^ 0x90
```

Zero-byte entries return `b""` directly without reading payload data.

---

## Creation (Write Support)

The native creator writes standard `SZS100__` archives:

1. Validates entry count (`1 <= count < 0x40000`).
2. Normalizes each path (`\` → `/`, strips leading `/`), rejects empty/blank names or NUL bytes, replaces `/` with `;`, encodes in CP932, and enforces the 256-byte limit.
3. Enforces `uint32` size limits on entry payloads.
4. Writes the 16-byte header (`SZS100__`, reserved `0`, `count`), fixed 272-byte directory records, and `XOR 0x90`-encoded payloads.

---

## Bounds & Validation

- File size must be at least `16` bytes (`0x10`) for header parsing and `0x10 + count * 0x110` for the full index.
- `magic` must equal `b"SZS1"`, offset `0x04` must be an ASCII digit (`'0'..'9'`), and offset `0x05..0x07` must equal `b"0__"`.
- `count` must satisfy `0 < count < 0x40000`.
- Every entry name must be valid CP932 and non-empty / non-whitespace.
- For every entry: `offset >= 0`, `size >= 0`, `offset <= file_size`, `size <= file_size - offset`, and for non-empty entries `offset >= index_end` (cannot overlap header/index table).
- Any violation raises `CorruptArchiveError`.
