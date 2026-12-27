# CDPA Resource Archive (`PACK/CDPA`) Specification

## Overview

The `PACK/CDPA` archive format is a flat, uncompressed resource container used by CDPA titles. It stores fixed-size 40-byte directory entries containing a 32-byte filename field, payload size, and payload offset, followed by raw file data. It has no standard filename extension.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/CDPA/ArcPACK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/CDPA/ArcPACK.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
| - Magic Signature (4 bytes ASCII: "PACK")                   |
| - Entry Count (int32 LE)                                    |
+-------------------------------------------------------------+
| Index Table at 0x08 (0x28 = 40 bytes * count)               |
| - Entry Name (32 bytes, null-padded CP932/Shift_JIS)        |
| - Payload Size (uint32 LE at +0x20)                         |
| - Payload Offset (uint32 LE at +0x24)                       |
+-------------------------------------------------------------+
| Raw File Payloads (starts at 0x08 + 0x28 * count)           |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"PACK"` (`0x4B434150` LE). |
| `0x04` | 4 | `int32` | Number of entries (`count`). |

Validation rules:
- `0 < count < 0x40000` (262,144)
- `data_offset = 0x08 + count * 0x28 <= file_size`
- For every entry:
  - Decoded filename is non-empty and not whitespace-only.
  - `offset >= data_offset`
  - `offset <= file_size` and `size <= file_size - offset`

---

## Index Entry (`0x28` = 40 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 32 | `byte[32]` | Fixed-width filename buffer (null-terminated/padded CP932). |
| `0x20` | 4 | `uint32` | Uncompressed payload size in bytes. |
| `0x24` | 4 | `uint32` | Absolute payload offset in bytes from start of archive. |

---

## Archive Properties

- **Tag**: `PACK/CDPA`
- **Aliases**: `CDPA/PACK`
- **Hierarchical**: `false` (flat archive)
- **Compression**: None (raw payloads)
- **Encryption**: None
- **Writable**: Supported by native backend

---

## Archive Creation

Creates a valid `PACK/CDPA` archive:
1. Validates `1 <= count < 0x40000` and each entry name is non-empty, non-whitespace, and fits within 32 CP932-encoded bytes.
2. Reserves `0x08 + count * 0x28` bytes at the start of the output stream.
3. Appends raw file payloads sequentially, recording each entry's `offset` and `size` (checking 32-bit unsigned bounds).
4. Seeks back to `0x00` and writes `"PACK"`, `count`, and the packed index table.
