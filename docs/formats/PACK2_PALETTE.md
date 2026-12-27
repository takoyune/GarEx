# Palette PACK2 Archive (`PACK2/Palette`) Specification

## Overview

The `PACK2/Palette` archive format is a hierarchical, uncompressed resource container used by Palette titles (`.pak`). It stores a variable-length directory table with bitwise-inverted (`XOR 0xFF`) CP932 filenames, followed by raw file payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Palette/ArcPAK2.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Palette/ArcPAK2.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (10 bytes at 0x00):                                  |
| - Magic Signature (6 bytes: "\x05PACK2")                    |
| - Entry Count (int32 LE at 0x06)                            |
+-------------------------------------------------------------+
| Variable-Length Index Table at 0x0A (count entries)         |
| - Name Length (uint8, 1..255)                               |
| - Entry Name (name_length bytes, CP932 XOR 0xFF)            |
| - Payload Offset (uint32 LE)                                |
| - Payload Size (uint32 LE)                                  |
+-------------------------------------------------------------+
| Raw File Payloads (starts immediately after index table)    |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 6 | `byte[6]` | Magic signature `b"\x05PACK2"` (`0x43415005` LE + `"K2"`). |
| `0x06` | 4 | `int32` | Number of entries (`count`). |

Validation rules:
- `0 < count < 0x40000` (262,144)
- `count <= (file_size - 0x0A) // 10` (minimum 10 bytes per index entry)
- For every entry:
  - `1 <= name_length <= 255`
  - Decoded filename (after `XOR 0xFF` and CP932 decoding) is non-empty and not whitespace-only.
  - After parsing the entire index table (`index_end`), every entry satisfies:
    - `offset >= index_end`
    - `offset <= file_size` and `size <= file_size - offset`

---

## Index Entry (variable size: `9 + name_length` bytes)

| Relative Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 1 | `uint8` | Byte length of the encoded filename (`name_length`). |
| `0x01` | `name_length` | `byte[]` | Filename encoded in CP932, each byte XOR'd with `0xFF`. |
| `0x01 + name_length` | 4 | `uint32` | Absolute payload offset in bytes from start of archive. |
| `0x05 + name_length` | 4 | `uint32` | Uncompressed payload size in bytes. |

---

## Archive Properties

- **Tag**: `PACK2/Palette`
- **Aliases**: `PALETTE/PACK2`, `PACK2`
- **Extensions**: `.pak`
- **Hierarchical**: `true`
- **Compression**: None (raw payloads)
- **Encryption**: Filename bytes XOR `0xFF` only
- **Contained formats**: `PGA`, `CHR/Palette`, `OGG`, `WAV`
- **Writable**: Supported by native backend

---

## Archive Creation

Creates a valid `PACK2/Palette` archive:
1. Validates `1 <= count < 0x40000`.
2. Normalizes path separators to `/` (stripping leading `/`), validates each name is non-empty, non-whitespace, and encodes to `1..255` CP932 bytes.
3. Reserves `0x0A + sum(1 + len(raw_name) + 8)` bytes at the start of the output stream.
4. Appends raw file payloads sequentially, recording each entry's `offset` and `size` (checking 32-bit unsigned bounds).
5. Seeks back to `0x00` and writes `b"\x05PACK2"`, `count`, and the packed index table with `XOR 0xFF` obfuscated filenames.
