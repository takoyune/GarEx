# Succubus Resource Archive (`ARC/ARC1`) Specification

## Overview

The `ARC/ARC1` archive format is the resource container format used by Succubus games, typically stored with the `.arc` file extension. It is a flat (non-hierarchical), uncompressed archive with fixed-size directory records and a 4-byte ASCII magic signature.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Succubus/ArcARC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Succubus/ArcARC.cs)

---

## File Header (`0x10` bytes)

All multi-byte integer fields are stored in **little-endian** byte order.

| Offset | Type | Description |
|---|---|---|
| `0x00` | `char[4]` | Magic signature: ASCII `ARC1` (`0x41 0x52 0x43 0x31`, `0x31435241` LE) |
| `0x04` | `int32` (LE) | Number of entries (`count`). Must satisfy `1 <= count <= 0x40000`. |
| `0x08` | `uint32` (LE) | Byte offset to the directory index table (`index_offset`). Must be `>= 0x10`. |
| `0x0C` | `uint32` (LE) | Reserved header field (not read by the opener; written as `0`). |

---

## Directory Index Table

Starting at `index_offset`, there are `count` consecutive fixed-size records of `0x18` (24) bytes each:

| Offset | Type | Description |
|---|---|---|
| `+0x00` | `char[0x10]` | Null-terminated, zero-padded entry filename (16 bytes max, CP932 / Shift-JIS). No subdirectories (`IsHierarchic = false`). |
| `+0x10` | `uint32` (LE) | Uncompressed entry payload size in bytes (`size`). |
| `+0x14` | `uint32` (LE) | Absolute byte offset of entry payload from the start of the archive (`offset`). |

### Validation Rules

1. `index_offset >= 0x10` and `index_offset < file_size`.
2. The full index table `[index_offset, index_offset + count * 0x18)` must lie within file bounds.
3. For every entry, `offset + size <= file_size` (bounds-checked without integer overflow).

---

## Payload Data & Type Hints

- Payloads are stored **raw** (uncompressed and unencrypted) at their absolute `offset` for `size` bytes.
- Entry types are inferred from filename extensions.
- When an entry has no recognized type (empty/unknown) and the archive filename stem matches `voice` (case-insensitive), its type is assigned to `"audio"`.

---

## Archive Creation (`can_write = True`)

Although the upstream C# opener marks `CanWrite = false`, the format layout is completely deterministic and supports native creation:

1. Validate that at least one file is provided and each entry basename fits within 16 bytes when encoded as CP932.
2. Validate that total archive size fits within a 32-bit unsigned integer (`0xFFFFFFFF`).
3. Write the 16-byte header with `index_offset = 0x10` and `reserved = 0`.
4. Write the `count * 0x18`-byte directory index with payloads laid out sequentially starting at `0x10 + count * 0x18`.
5. Write each entry's raw payload bytes in order.
