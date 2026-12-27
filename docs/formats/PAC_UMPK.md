# StudioJikkenshitsu Archive (`PAC/UMPK`) Specification

## Overview

The `PAC/UMPK` archive format is a flat, XOR-obfuscated audio/resource container used by the UM Utility engine (`StudioJikkenshitsu`). Each entry payload is XORed with a single-byte key derived from its filename, size, and numeric identifier.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/StudioJikkenshitsu/ArcUMPK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/StudioJikkenshitsu/ArcUMPK.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| File Header (0x1A + archive_name_length bytes at 0x00):     |
| - Magic Signature (4 bytes ASCII: "UMPK")                   |
| - Version (4 bytes ASCII: "0001")                           |
| - Reserved (16 bytes at 0x08..0x18)                         |
| - Archive Name Length (uint8 at 0x18)                       |
| - Archive Name + terminator (1 + archive_name_length bytes) |
+-------------------------------------------------------------+
| Directory Header (12 bytes at base_offset):                 |
| - Marker (uint32 LE, must be 0)                             |
| - Reserved (uint32 LE at base_offset + 4)                   |
| - Entry Count (int32 LE at base_offset + 8)                 |
+-------------------------------------------------------------+
| Variable-Length Index Records at base_offset + 12           |
|   Repeat `count` times:                                     |
|   - rec_length (uint32 LE)                                  |
|   - size (uint32 LE)                                        |
|   - rel_offset (uint32 LE, relative to base_offset + 8)     |
|   - id (uint32 LE)                                          |
|   - name_length (uint32 LE)                                 |
|   - name (CP932 bytes, length = name_length)                |
+-------------------------------------------------------------+
| XOR-Encrypted File Payloads                                 |
+-------------------------------------------------------------+
```

---

## Header & Directory Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"UMPK"` (`0x4B504D55`). |
| `0x04` | 4 | `char[4]` | Version string `"0001"`. |
| `0x08` | 16 | `byte[16]` | Reserved / unknown (written as zeroes). |
| `0x18` | 1 | `uint8` | Archive name length (`archive_name_length`). |
| `base_offset` | 4 | `uint32` | Directory marker (must equal `0`). |
| `base_offset + 4` | 4 | `uint32` | Reserved / unknown (written as `0`). |
| `base_offset + 8` | 4 | `int32` | Number of entries (`count`). |

Where `base_offset = 0x1A + archive_name_length`.

Validation rules:
- `0 < count <= 500_000`
- For each index record:
  - `name_length <= 4096`
  - `rec_length >= 16 + name_length`
  - `index_offset + 4 + rec_length <= file_size`
  - `entry_offset = base_offset + 8 + rel_offset`
  - `entry_offset <= file_size` and `size <= file_size - entry_offset`

---

## Per-Entry XOR Key Derivation

Each entry's payload is obfuscated by XORing every byte with a single byte key computed as:

```python
name_sum = sum(ord(ch) for ch in raw_name) & 0xFFFFFFFF
key = (size + entry_id) & 0xFFFFFFFF
key = (key + name_sum + (key >> 8) + (key >> 16) + (key >> 24)) & 0xFF
if key == 0:
    key = 0x37
```

---

## Archive Creation

Creates a valid `PAC/UMPK` archive:
1. Validates `1 <= count <= 500_000` and each CP932-encoded entry name is at most `4096` bytes.
2. Writes the `0x1A`-byte header (`"UMPK"`, `"0001"`, zeroes) followed by directory header `(0, 0, count)`.
3. Assigns sequential `id = 0..count-1` and writes variable-length index records with `rel_offset` relative to `base_offset + 8`.
4. Computes each entry's single-byte XOR key and appends the XOR-encrypted payloads.
