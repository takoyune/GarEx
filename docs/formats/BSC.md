# Bishop BSC (.bsc / .bsg) Format Specification

## Overview

The `BSC` format is a sequential composite image archive used by **Bishop**. It packs between 1 and 255 embedded BSG image blocks immediately after a 32-byte header beginning with the ASCII signature `BSS-Composition\0`.

- **Engine**: Bishop
- **Tag**: `BSC`
- **Aliases**: `BISHOP/BSC`
- **Default Extensions**: `.bsc`, `.bsg`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcBSC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Bishop/ArcBSC.cs)

---

## Binary Layout

```text
+-----------------------------------------------------------------+
| Archive Header (0x20 / 32 bytes):                               |
|   0x00..0x0F: magic = "BSS-Composition\0" (starts with "BSS-")  |
|   0x10:       reserved / unknown (uint8)                        |
|   0x11:       count (uint8, 1..255; 0 is invalid)               |
|   0x12..0x1F: reserved / padding (14 bytes)                     |
+-----------------------------------------------------------------+
| Entry 0 (starting at 0x20):                                     |
|   +0x00..+0x3F: BSG entry header (0x40 / 64 bytes)              |
|     +0x36..+0x39: data_size (uint32 LE)                         |
|   +0x40..+(0x40 + data_size - 1): entry payload                 |
+-----------------------------------------------------------------+
| Entry 1 .. Entry (count - 1):                                   |
|   Stored sequentially with identical 0x40 + data_size framing   |
+-----------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[16]` | `magic` | Must equal `b"BSS-Composition\x00"` (begins with `b"BSS-"`, uint32 LE `0x2D535342`). |
| `0x10` | `uint8` | `reserved` | Unused by the reader; written as `0x00`. |
| `0x11` | `uint8` | `count` | Number of sequential BSG entries. Must be non-zero (`1..255`). |
| `0x12` | `byte[14]` | `padding` | Unused by the reader; zero-filled when writing. |

---

## Entry Framing

There is no separate directory table. Entries are laid out back-to-back starting at offset `0x20`:

1. Read `data_size` as a little-endian `uint32` at `current_offset + 0x36`.
2. Total entry size is `entry_size = 0x40 + data_size`.
3. Entry metadata:
   - **Name**: `{base_name}#{i:03d}.bsg` (where `base_name` is the archive stem and `i` is the 0-based index).
   - **Type**: `"image"`.
   - **Offset**: `current_offset`.
   - **Size**: `0x40 + data_size`.
4. Advance `current_offset += entry_size` and repeat `count` times.

---

## Bounds & Validation

The decoder enforces strict bounds checks and raises `CorruptArchiveError` on invalid input:

- File size must be at least `0x20` bytes.
- First 16 bytes must equal `b"BSS-Composition\x00"`.
- `count` at offset `0x11` must be non-zero (`1..255`).
- For each entry `0 <= i < count`:
  - `current_offset + 0x40 <= file_size` (entry header must fit inside the file).
  - `current_offset + 0x40 + data_size <= file_size` (entry payload must fit inside the file).
- `read_entry` validates non-negative offset/size and ensures `offset + size <= file_size`.

---

## Archive Creation

When creating a `.bsc` archive:

- Input file count must satisfy `1 <= count <= 255`; otherwise `ValueError` is raised.
- If an input file already has length `>= 0x40` and its embedded `uint32 LE` size at offset `0x36` satisfies `0x40 + data_size == len(content)`, it is written verbatim as a BSG entry.
- Otherwise, the raw payload is wrapped in a zero-initialized `0x40`-byte header with `data_size = len(content)` stored at `+0x36` (raises `ValueError` if `len(content) > 0xFFFFFFFF`).
