# Tanaka Tatsuhiro Resource Archive (`ARC0/WILL`) Specification

## Overview

The `ARC0/WILL` archive format is a flat (non-hierarchical), uncompressed resource container format used by Tanaka Tatsuhiro's engine games, typically stored with the `.arc` file extension. It uses a 16-byte little-endian header with either the `ARC0` or `TFA0` magic signature, followed by a contiguous table of 32-byte directory records and raw entry payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcARC0.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcARC0.cs)

---

## File Header (`0x10` bytes)

All multi-byte integer fields are stored in **little-endian** byte order.

| Offset | Type | Description |
|---|---|---|
| `0x00` | `char[4]` | Magic signature: ASCII `ARC0` (`0x30435241` LE) or `TFA0` (`0x30414654` LE). |
| `0x04` | `uint32` (LE) | Total archive file size in bytes (`total_size`). Must equal the actual archive size. |
| `0x08` | `int32` (LE) | Number of entries (`count`). Must satisfy `1 <= count <= 0x40000`. |
| `0x0C` | `uint32` (LE) | Reserved header field (not read by the opener; written as `0`). |

---

## Directory Index Table

Starting immediately at offset `0x10`, there are `count` consecutive fixed-size records of `0x20` (32) bytes each:

| Offset | Type | Description |
|---|---|---|
| `+0x00` | `uint32` (LE) | Absolute byte offset of the entry payload from the start of the archive (`offset`). |
| `+0x04` | `uint32` (LE) | Uncompressed entry payload size in bytes (`size`). |
| `+0x08` | `uint32` (LE) | Reserved field (not read by the opener; written as `0`). |
| `+0x0C` | `char[0x14]` | Null-terminated, zero-padded entry filename (20 bytes max, CP932 / Shift-JIS). Flat namespace (`IsHierarchic = false`). |

---

## Validation Rules

1. File size must be at least `0x10` bytes.
2. Magic bytes at `0x00` must be `ARC0` or `TFA0`.
3. `total_size` at `0x04` must match the exact file length.
4. `count` at `0x08` must be sane (`1 <= count <= 0x40000`).
5. The directory table `[0x10, 0x10 + count * 0x20)` must fit within the file length without overflow.
6. Every entry payload `[offset, offset + size)` must lie within the file length (`offset <= file_size` and `size <= file_size - offset`).

---

## Payload Data

- Entry payloads are stored **raw** (uncompressed and unencrypted) at their declared `offset` for `size` bytes.
- Entry types are inferred from filename extensions.

---

## Archive Creation (`can_write = True`)

Although the upstream C# opener declares `CanWrite = false`, the format layout is completely deterministic and supports native creation:

1. Validate that `1 <= count <= 0x40000` and each entry basename fits within `0x14` (20) bytes when encoded as CP932 with no embedded NUL byte.
2. Validate that the total archive size fits within a 32-bit unsigned integer (`0xFFFFFFFF`).
3. Write the 16-byte header with magic `ARC0`, `total_size`, `count`, and reserved `0`.
4. Write the `count * 0x20`-byte directory index with payloads placed sequentially starting at `0x10 + count * 0x20`.
5. Write each entry's raw payload bytes in order.
