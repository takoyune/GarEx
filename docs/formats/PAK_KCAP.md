# Technical Format Specification: PAK/KCAP

- **Format Tag**: `PAK/KCAP` (Aliases: `KCAP`, `LEAF/KCAP`)
- **Engine**: Leaf
- **Primary Extension**: `.pak`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcPAK.cs
- **Signature**: `0x5041434B` (`"KCAP"`)
- **Implementation**: `src/garex/backends/native/formats/leaf_kcap.py`

---

## 1. Overview

`PAK/KCAP` is a flat (non-hierarchical) resource archive format used by Leaf games. It begins with the 4-byte ASCII magic `"KCAP"` followed by one of three index table layouts (version 0, version 1 with either an 8-byte or 12-byte header, or version 2 with a 16-byte header). Entries may be stored raw or compressed using Okumura 1989 LZSS preceded by an 8-byte per-entry header.

---

## 2. Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

### Version Detection

After verifying the 4-byte signature `"KCAP"` at offset `0x00`:

| Version | Count Offset | `index_offset` | Entry Size | First Entry Offset Field | Detection Condition |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `0` | `0x04` (`int32`) | `0x08` | `0x20` | `0x20` (`uint32`) | `count * 0x20 + 0x08 == first_offset` |
| `1` (compact header) | `0x04` (`int32`) | `0x08` | `0x24` | `0x24` (`uint32`) | `count * 0x24 + 0x08 == first_offset` |
| `1` (extended header) | `0x08` (`int32`) | `0x0C` | `0x24` | `0x28` (`uint32`) | `count * 0x24 + 0x0C == first_offset` |
| `2` | `0x0C` (`int32`) | `0x10` | `0x2C` | `0x34` (`uint32`) | `count * 0x2C + 0x10 == first_offset` |

---

### Index Entry Structures

#### Version 0 (`0x20` bytes per entry)

All entries are implicitly packed (`is_packed = true`).

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[0x18]` | `name` | Null-terminated filename (CP932 / Shift-JIS) |
| `0x18` | `uint32` | `offset` | Absolute offset of entry payload in archive |
| `0x1C` | `uint32` | `size` | Stored payload size in bytes |

#### Version 1 (`0x24` bytes per entry)

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `int32` | `is_packed` | Non-zero if entry payload is LZSS-compressed |
| `0x04` | `char[0x18]` | `name` | Null-terminated filename (CP932 / Shift-JIS) |
| `0x1C` | `uint32` | `offset` | Absolute offset of entry payload in archive |
| `0x20` | `uint32` | `size` | Stored payload size in bytes |

#### Version 2 (`0x2C` bytes per entry)

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `int32` | `is_packed` | Non-zero if entry payload is LZSS-compressed |
| `0x04` | `char[0x18]` | `name` | Null-terminated filename (CP932 / Shift-JIS) |
| `0x1C` | `uint32` | `crc` | Entry checksum (informational) |
| `0x20` | `uint32` | `unpacked_size` | Uncompressed payload size in bytes |
| `0x24` | `uint32` | `offset` | Absolute offset of entry payload in archive |
| `0x28` | `uint32` | `size` | Stored payload size in bytes |

Zero-size entries (`size == 0`) are skipped.

---

### Packed Entry Payload

When an entry is marked packed (`is_packed == true`), its on-disk payload starts with an 8-byte header followed by an Okumura 1989 LZSS stream (ring buffer size `4096`, initial write position `0xFEE`, ring buffer fill `0x00`):

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `uint32` | `reserved` | Header value skipped by decoder |
| `0x04` | `uint32` | `unpacked_size` | Uncompressed output length in bytes |
| `0x08` | `uint8[size - 8]` | `lzss_data` | Okumura 1989 LZSS compressed stream |

---

## 3. Structural Validation & Security Bounds

1. Header must start with exact bytes `"KCAP"`.
2. `0 < count <= 0x40000` (262,144 entries).
3. The computed `first_offset` (`index_offset + count * entry_size`) must match the header's first entry offset field and not exceed the archive size.
4. Every non-zero entry must satisfy `offset + size <= file_size`.
5. Every packed entry must have `size >= 8`.
6. Uncompressed size for packed entries is strictly bounded to prevent decompression bombs.
