# Abel ADVEngine Archive (`ARC/ADVENGINE`) Specification

## Overview

`ARC/ADVENGINE` is a flat resource archive format used by Abel subsidiaries and ADVEngine games (typically extensionless files). It starts with the 4-byte ASCII magic `arc\0`, followed by an Okumura 1989 LZSS-compressed directory index and raw/encoded entry payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Abel/ArcARC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Abel/ArcARC.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (0x18 = 24 bytes)                                    |
| - 0x00: Magic b"arc\x00" (uint32 LE = 0x00637261)          |
| - 0x04: Reserved / unknown (uint32 LE)                      |
| - 0x08: Entry count (int32 LE)                              |
| - 0x0C: Base payload offset (uint32 LE)                     |
| - 0x10: Packed index size in bytes (uint32 LE)              |
| - 0x14: Unpacked index size in bytes (int32 LE)             |
+-------------------------------------------------------------+
| Compressed Index at 0x18 (packed_size bytes)                |
| - Okumura 1989 LZSS stream (4 KiB ring, init 0xFEE, fill 0) |
| - Decompresses to `index_size` bytes containing `count`     |
|   fixed-size 0x26-byte directory entries                    |
+-------------------------------------------------------------+
| Entry Payloads starting at base_offset                      |
| - Raw bytes, ACD\0 scripts, or CMP\0 containers             |
+-------------------------------------------------------------+
```

### Header (`0x18` = 24 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `b"arc\x00"` (`0x00637261` little-endian). |
| `0x04` | 4 | `uint32` | Reserved / ignored field. |
| `0x08` | 4 | `int32` | Number of entries (`count`). |
| `0x0C` | 4 | `uint32` | Base byte offset added to every entry's relative offset. |
| `0x10` | 4 | `uint32` | Compressed index stream length in bytes (`packed_size`). |
| `0x14` | 4 | `int32` | Uncompressed index length in bytes (`index_size`). |

### Index Entry (`0x26` = 38 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 30 | `char[30]` | Null-terminated filename (CP932 / Shift-JIS). |
| `0x1E` | 4 | `uint32` | Relative offset from `base_offset`. |
| `0x22` | 4 | `uint32` | Stored entry size in bytes. |

---

## Validation Constraints

- File length must exceed 24 bytes and start with `b"arc\x00"`.
- `1 <= count < 0x40000` (262,144).
- `0x18 < base_offset < file_size`.
- `packed_size > 0` and `0x18 + packed_size <= file_size`.
- `0 < index_size <= DEFAULT_MAX_DECOMPRESS_SIZE` (256 MiB).
- `index_size // 0x26 == count`.
- Every decompressed entry must have a non-empty filename and satisfy `base_offset + rel_offset + size <= file_size`.

---

## Entry Encodings

### `.acd` Scripts (`ACD\0`)

When an entry's size is greater than 8 bytes, its filename ends with `.acd`, and its payload begins with `b"ACD\x00"`:
- Bytes `0..7` are preserved unchanged.
- Bytes `8..size-1` are decrypted by `b = 0xFF - b` (equivalent to `b ^ 0xFF`).
- Entry type is reported as `"script"`.

### `.cmp` Containers (`CMP\0`)

When an entry's size is greater than 12 bytes, its filename ends with `.cmp`, and its payload begins with `b"CMP\x00"`:
- Read `offset` (`uint32 LE`) at entry offset `+0x08`.
- If `offset >= entry.size`, return the raw entry bytes.
- If `data[offset] == 0` and `offset + 0x11 <= entry.size`:
  - Read `packed_size` (`uint32 LE`) at `offset + 0x05`.
  - If `packed_size == entry.size - (offset + 0x11)`, decompress the slice `data[offset + 0x11 : offset + 0x11 + packed_size]` using Okumura 1989 LZSS (bounded by `DEFAULT_MAX_DECOMPRESS_SIZE`).
- Otherwise, return the raw slice `data[offset:]`.

### Other Entries

Returned verbatim as raw byte slices.

---

## Aliases

- Canonical tag: `ARC/ADVENGINE`
- Aliases: `ADVENGINE`, `ABEL/ARC`
- Extensions: extensionless (`""`)
- Write support: Read-only (`can_write = False`)
