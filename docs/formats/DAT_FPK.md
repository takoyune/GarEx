# Abel Resource Archive (`DAT/FPK`) Specification

## Overview

`DAT/FPK` is a flat, uncompressed resource archive format used by Abel visual novels (`.dat` files). It begins with the 4-byte ASCII magic `FPK\0`, followed by an index table of `(offset, size)` pairs and a separate block of null-terminated filenames.

Contained resource aliases noted upstream include `.ALP` (`DAT/GENERIC`) and `.JCP` (`WAV`), alongside `.CBF` images and `.WAV` audio.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Abel/ArcFPK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Abel/ArcFPK.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (12 bytes)                                           |
| - 0x00: Magic b"FPK\x00" (uint32 LE = 0x004B5046)          |
| - 0x04: Entry count (int32 LE)                              |
| - 0x08: Names table size in bytes (uint32 LE)               |
+-------------------------------------------------------------+
| Index Table at 0x0C (count * 8 bytes)                       |
| - Repeated `count` times:                                   |
|   - +0x00: Absolute payload offset (uint32 LE)              |
|   - +0x04: Payload size in bytes (uint32 LE)                |
+-------------------------------------------------------------+
| Names Table at 0x0C + (count * 8) (names_size bytes)        |
| - `count` consecutive null-terminated CP932/Shift-JIS names |
+-------------------------------------------------------------+
| Raw File Payloads                                           |
| - Referenced directly by each entry's (offset, size)        |
+-------------------------------------------------------------+
```

### Header (`0x0C` = 12 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `b"FPK\x00"` (`0x004B5046` little-endian). |
| `0x04` | 4 | `int32` | Number of entries in the archive (`count`). |
| `0x08` | 4 | `uint32` | Total byte length of the null-terminated filename buffer (`names_size`). |

### Index Table Entry (`0x08` = 8 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Absolute byte offset of the entry payload from the start of the file. |
| `0x04` | 4 | `uint32` | Uncompressed payload length in bytes. |

### Names Table

The names table immediately follows the index table at offset `12 + count * 8` and spans `names_size` bytes. It stores `count` sequential null-terminated C strings encoded in CP932 (Shift-JIS), aligned by index order with the `(offset, size)` table.

---

## Validation Constraints

- File length must be at least 12 bytes and begin with `b"FPK\x00"`.
- `1 <= count <= 0x40000` (262,144).
- `0 < names_size < file_size`.
- `12 + count * 8 + names_size <= file_size`.
- Every filename must be non-empty and null-terminated within `names_size`.
- Every entry must satisfy `offset + size <= file_size`.

---

## Compression / Encryption

None. Entries are stored verbatim as raw byte slices at their declared offsets.

---

## Aliases

- Canonical tag: `DAT/FPK`
- Alias: `ABEL/FPK`
- Extension: `.dat`
- Write support: Read-only (`can_write = False`)
