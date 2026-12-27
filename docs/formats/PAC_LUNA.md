# LunaSoft Archive (`PAC/LUNA`) Specification

## Overview

The `PAC/LUNA` archive format is a hierarchical, uncompressed resource container (`.pac`) used by LunaSoft titles. It stores CP932-encoded entry filenames in fixed-size directory records followed by raw file payloads addressed relative to a base offset.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/LunaSoft/ArcPAC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/LunaSoft/ArcPAC.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (16 bytes at 0x00):                                  |
| - Magic Signature (4 bytes: 0x82 0xCF 0x82 0xAD / "ぱく")   |
| - Entry Count (int32 LE)                                    |
| - Base Offset (uint32 LE)                                   |
| - Reserved (4 bytes)                                        |
+-------------------------------------------------------------+
| Directory Table at 0x10 (count records)                     |
|   32-bit offset variant: 0x10C (268) bytes per record       |
|   64-bit offset variant: 0x110 (272) bytes per record       |
+-------------------------------------------------------------+
| Raw File Payloads (starting at Base Offset)                 |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Magic signature `0xAD82CF82` (bytes `\x82\xcf\x82\xad`, `"ぱく"` in CP932). |
| `0x04` | 4 | `int32` | Number of entries (`count`). |
| `0x08` | 4 | `uint32` | Base offset (`base_offset`) added to every entry's relative offset. |
| `0x0C` | 4 | `uint32` | Reserved / padding (written as `0`). |

Validation rules:
- `0 < count <= 500_000`
- `base_offset <= file_size`
- Directory table ends within `file_size`.
- For every entry:
  - `1 <= name_length <= 0x100`
  - `0 <= base_offset + rel_offset <= file_size`
  - `size <= file_size - (base_offset + rel_offset)`

---

## Directory Entry

The format has two directory record variants tried in order (32-bit first, then 64-bit):

### 32-bit Offset Variant (`0x10C` = 268 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x000` | 256 | `byte[256]` | CP932-encoded filename buffer (`name_length` bytes read, null-terminated if shorter). |
| `0x100` | 4 | `uint32` | Relative payload offset (`offset = base_offset + rel_offset`). |
| `0x104` | 4 | `uint32` | Payload size in bytes. |
| `0x108` | 4 | `uint32` | Filename byte length (`1..256`). |

### 64-bit Offset Variant (`0x110` = 272 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x000` | 256 | `byte[256]` | CP932-encoded filename buffer (`name_length` bytes read, null-terminated if shorter). |
| `0x100` | 8 | `int64` | Relative payload offset (`offset = base_offset + rel_offset`). |
| `0x108` | 4 | `uint32` | Payload size in bytes. |
| `0x10C` | 4 | `uint32` | Filename byte length (`1..256`). |

---

## Archive Creation

Creates a valid 32-bit offset `PAC/LUNA` archive:
1. Validates `1 <= count <= 500_000`, each entry name encodes to `1..256` CP932 bytes, and payloads fit in `uint32`.
2. Sets `base_offset = 0x10 + count * 0x10C` and reserves that space at the start of the output stream.
3. Appends raw file payloads sequentially, recording each entry's relative offset, size, and filename byte length.
4. Seeks back to `0x00` and writes magic, `count`, `base_offset`, `0`, and the packed directory table.
