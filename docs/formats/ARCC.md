# Hexenhaus ARCC Format Specification

## Overview

The `ARCC` format is a non-hierarchical resource archive container used by **Hexenhaus** visual novels (`.arc` files). It organizes directory metadata across tagged sections (`NAME`, `NIDX`, `EIDX`, `CINF`, `ADDR`), obfuscates CP932 entry names with single-byte XOR (`0x69`), and stores each resource payload inside a `FILE`-tagged chunk.

- **Developer / Engine**: Hexenhaus
- **Tag**: `ARCC`
- **Aliases**: `HEXENHAUS/ARCC`
- **Default Extension**: `.arc`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcARCC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Hexenhaus/ArcARCC.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (0x2A / 42 bytes):                                         |
|   0x00: magic = "ARCC" (uint32 LE = 0x43435241)                   |
|   0x04..0x13: reserved (16 bytes)                                 |
|   0x14: count (int32 LE, 0 < count < 0x40000)                     |
|   0x18..0x29: reserved (18 bytes)                                 |
+-------------------------------------------------------------------+
| NAME section (at 0x2A, 0x0E / 14 bytes):                          |
|   +0x00: "NAME" (4 bytes)                                         |
|   +0x04: addr_offset (int64 LE, absolute offset to ADDR section)  |
|   +0x0C: reserved (2 bytes)                                       |
+-------------------------------------------------------------------+
| NIDX section (at 0x38, 4 + 8 * count bytes):                      |
|   +0x00: "NIDX" (4 bytes)                                         |
|   Repeated count times (8 bytes each):                            |
|     +0x00: reserved (2 bytes)                                     |
|     +0x02: name_offset (uint32 LE)                                |
|     +0x06: reserved (2 bytes)                                     |
+-------------------------------------------------------------------+
| EIDX section (4 + 8 * count bytes):                               |
|   +0x00: "EIDX" (4 bytes)                                         |
|   Repeated count times: 8 bytes (entry index metadata)            |
+-------------------------------------------------------------------+
| CINF section:                                                     |
|   +0x00: "CINF" (4 bytes)                                         |
|   Repeated count times (12 + name_length bytes each):             |
|     +0x00: reserved (6 bytes)                                     |
|     +0x06: name_length (uint16 LE)                                |
|     +0x08: reserved (2 bytes)                                     |
|     +0x0A: name_bytes (byte[name_length], CP932 XOR 0x69)         |
|     +0x0A+name_length: reserved (2 bytes)                         |
+-------------------------------------------------------------------+
| ADDR section (at addr_offset, 4 + 12 * count bytes):              |
|   +0x00: "ADDR" (4 bytes)                                         |
|   Repeated count times (12 bytes each):                           |
|     +0x00: reserved (2 bytes)                                     |
|     +0x02: file_offset (int64 LE, absolute offset to FILE chunk)  |
|     +0x0A: reserved (2 bytes)                                     |
+-------------------------------------------------------------------+
| FILE chunks (at each file_offset):                                |
|   +0x00: "FILE" (4 bytes)                                         |
|   +0x04..0x17: reserved (20 bytes)                                |
|   +0x18: size (uint32 LE, payload length in bytes)                |
|   +0x1C..0x21: reserved (6 bytes)                                 |
|   +0x22: payload (byte[size])                                     |
+-------------------------------------------------------------------+
```

---

## Name Obfuscation

Entry names in the `CINF` section are stored as CP932 byte strings XORed byte-for-byte with `0x69`:

```text
decoded_byte = encoded_byte ^ 0x69
```

Since XOR is self-inverse, the creator applies the exact same operation when encoding entry names.

---

## Creation (Write Support)

The native creator writes standard uncompressed `ARCC` archives:

1. Validates entry count (`1 <= count < 0x40000`).
2. Extracts the basename of each path (non-hierarchical archive), rejects empty names or NUL bytes, encodes in CP932, and enforces `uint16` name length (`<= 65535`) and `uint32` payload size limits.
3. Emits the 42-byte `ARCC` header, `NAME`, `NIDX`, `EIDX`, `CINF` (with XOR-`0x69` names), `ADDR`, and sequential `FILE` chunks.

---

## Bounds & Validation

- File size must be at least `0x2A + 0x0E + 4` (`60`) bytes.
- `magic` must equal `b"ARCC"`.
- `count` must satisfy `0 < count < 0x40000` and minimum index size must fit within `file_size`.
- Section tags `NAME` (at `0x2A`), `NIDX` (at `0x38`), `EIDX`, `CINF`, and `ADDR` (at `addr_offset`) must all match.
- `addr_offset` and `addr_offset + 4 + 12 * count` must lie within `file_size`.
- Every `CINF` record and its `name_length` bytes must lie within `file_size` and decode to a non-empty name.
- Every `ADDR` `file_offset` must satisfy `0 <= file_offset <= file_size`.
- For entries whose chunk begins with `b"FILE"`: the `0x22`-byte `FILE` header and `size` payload bytes must lie within `file_size`; entries with `size == 0` are omitted from the listing.
- Any violation raises `CorruptArchiveError`.
