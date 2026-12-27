# Pajamas Adventure System Archive (`GAMEDAT`) Specification

## Overview

The `GAMEDAT` archive format is a flat, uncompressed resource container (`.dat`, `.pak`) used by the Pajamas Adventure System engine. It stores fixed-width CP932-encoded entry filenames followed by a separate offset/size index table and contiguous raw file payloads. Encrypted `textdata.bin` scenario files use a simple rolling XOR stream cipher.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Pajamas/ArcGameDat.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Pajamas/ArcGameDat.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (16 bytes at 0x00):                                  |
| - Magic Prefix (11 bytes: "GAMEDAT PAC")                    |
| - Version Byte (1 byte: 'K' = v1, '2' = v2)                 |
| - Entry Count (int32 LE)                                    |
+-------------------------------------------------------------+
| Name Table at 0x10 (count * name_length bytes)              |
|   v1 ("GAMEDAT PACK"): 16 bytes per entry                   |
|   v2 ("GAMEDAT PAC2"): 32 bytes per entry                   |
+-------------------------------------------------------------+
| Index Table at 0x10 + count * name_length (count * 8 bytes) |
|   uint32 LE relative_offset, uint32 LE size                 |
+-------------------------------------------------------------+
| File Payloads (starting at base_offset)                     |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 11 | ASCII | Magic prefix `"GAMEDAT PAC"`. |
| `0x0B` | 1 | `uint8` | Version identifier: `0x4B` (`'K'`, v1) or `0x32` (`'2'`, v2). |
| `0x0C` | 4 | `int32` | Number of entries (`count`). |

Validation rules:
- `0 < count <= 0xFFFFF` (`1_048_575`)
- `base_offset = 0x10 + name_length * count + 8 * count`
- `base_offset <= file_size`
- For every entry:
  - Non-empty null-terminated CP932 filename within `name_length` bytes
  - `offset = base_offset + relative_offset`
  - `base_offset <= offset <= file_size`
  - `size <= file_size - offset`

---

## PJADV `textdata.bin` Obfuscation

When an entry name ends with `textdata.bin` (case-insensitive) and its payload is at least 5 bytes long beginning with `95 6B 3C 9D 63`, it is decrypted using a rolling XOR key:

```python
key = 0xC5
for i in range(len(data)):
    data[i] ^= key
    key = (key + 0x5C) & 0xFF
```

The encrypted magic `95 6B 3C 9D 63` decrypts to ASCII `"PJADV"`.

---

## Archive Creation

Creates a version 2 (`GAMEDAT PAC2`) archive with 32-byte CP932 filename fields:
1. Validates `1 <= count <= 0xFFFFF` and that each entry name encodes to `1..32` CP932 bytes.
2. If an entry ends with `textdata.bin` (case-insensitive) and starts with `"PJADV"`, encrypts it with the symmetric rolling XOR cipher (`key = 0xC5`, step `0x5C`).
3. Reserves `base_offset = 0x10 + 32 * count + 8 * count` bytes at the start of the output stream.
4. Appends payloads sequentially while recording relative offsets and sizes, ensuring `uint32` bounds.
5. Seeks to `0x00` and writes the header, name table, and index table.
