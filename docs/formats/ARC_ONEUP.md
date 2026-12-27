# One-up Resource Archive (`ARC/ONE-UP`) Specification

## Overview

The `ARC/ONE-UP` archive format is the resource container format used by One-up games, typically stored with the `.arc` file extension. It is a hierarchical (`IsHierarchic = true`), uncompressed archive with a 4-byte magic signature and a variable-length UTF-16LE directory index table.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/OneUp/ArcARC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/OneUp/ArcARC.cs)

---

## File Header (`0x0C` bytes)

All multi-byte integer fields are stored in **little-endian** byte order.

| Offset | Type | Description |
|---|---|---|
| `0x00` | `bytes[4]` | Magic signature: `\x00ARC` (`0x00 0x41 0x52 0x43`, `0x43524100` LE) |
| `0x04` | `uint32` (LE) | Absolute byte offset to the start of payload data (`data_offset`). Must satisfy `0x0C <= data_offset < file_size`. |
| `0x08` | `int32` (LE) | Number of entries (`count`). Must satisfy `1 <= count <= 0x40000`. |

---

## Directory Index Table

Starting at `0x0C`, there are `count` consecutive variable-length records:

| Offset | Type | Description |
|---|---|---|
| `+0x00` | `uint32` (LE) | Byte length of the filename (`name_length`). Must be even and `<= 0x400` (1024 bytes). |
| `+0x04` | `bytes[name_length]` | Entry path encoded in **UTF-16LE** (no null terminator). Supports subdirectories (`/` or `\` separators). |
| `+0x04 + name_length` | `uint32` (LE) | Uncompressed entry payload size in bytes (`size`). |

### Validation Rules

1. File size must be at least `0x0C` bytes and start with `b"\x00ARC"`.
2. `1 <= count <= 0x40000`.
3. `0x0C <= data_offset < file_size`.
4. For every entry record, `index_offset + 4 + name_length + 4` must not exceed `data_offset` or `file_size`.
5. `name_length` must be even (`name_length % 2 == 0`) and `<= 0x400`.
6. Entry payloads are contiguous starting at `data_offset`; for every entry, `entry_offset + size <= file_size` (checked without integer overflow).

---

## Payload Data & Type Hints

- Payloads are stored **raw** (uncompressed and unencrypted) sequentially starting at `data_offset`.
- Entry `i` starts at `data_offset + sum(size_0 .. size_{i-1})` for `size_i` bytes.
- Entry types are inferred from filename extensions (`image`, `audio`, `script`, or `unknown`).

---

## Archive Creation (`can_write = True`)

Although the upstream C# opener marks `CanWrite = false`, the format layout is completely deterministic and supports native creation:

1. Validate that at least one file is provided and `count <= 0x40000`.
2. Encode each relative entry path as UTF-16LE (`errors="strict"`), ensuring byte length is `<= 0x400`.
3. Compute `data_offset = 0x0C + sum(4 + len(encoded_name) + 4 for each entry)`.
4. Validate that `data_offset + sum(len(content))` fits within a 32-bit unsigned integer (`0xFFFFFFFF`).
5. Write the 12-byte header (`b"\x00ARC"`, `data_offset`, `count`).
6. Write each directory index record (`name_length`, `encoded_name`, `size`).
7. Write each entry's raw payload bytes in order.
