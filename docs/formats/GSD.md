# MicroVision Audio Resource Archive (`GSD`) Specification

## Overview

The `GSD` format is an uncompressed audio resource archive used by MicroVision titles (`.gsd`). It stores a flat sequence of indexed audio entries named sequentially (`00000.wav`, `00001.wav`, ...).

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/MicroVision/ArcGSD.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/MicroVision/ArcGSD.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (0x34 = 52 bytes at 0x00):                           |
| - 0x00..0x03: Magic signature "GSD\0" (0x00445347 LE)       |
| - 0x04..0x07: Unknown / reserved (4 bytes, written as 0)    |
| - 0x08..0x0B: Base data offset (uint32 LE)                  |
| - 0x0C..0x1B: Unknown / reserved (16 bytes, written as 0)   |
| - 0x1C..0x1F: Entry count (int32 LE)                        |
| - 0x20..0x33: Unknown / reserved (20 bytes, written as 0)   |
+-------------------------------------------------------------+
| Index Table at 0x34 (0x20 = 32 bytes * count):              |
| - +0x00..+0x03: Relative offset from base_offset (uint32 LE)|
| - +0x04..+0x07: Entry size in bytes (uint32 LE)             |
| - +0x08..+0x1F: Reserved / metadata (24 bytes, written as 0)|
+-------------------------------------------------------------+
| Audio Payloads (referenced via base_offset + rel_offset)    |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"GSD\0"` (`0x00445347` LE). |
| `0x04` | 4 | `uint32` | Reserved / unknown (zero when writing). |
| `0x08` | 4 | `uint32` | `base_offset`: base offset added to each entry's relative offset. |
| `0x0C` | 16 | `bytes` | Reserved / unknown (zero when writing). |
| `0x1C` | 4 | `int32` | `count`: number of entries in the archive. |
| `0x20` | 20 | `bytes` | Reserved / unknown (zero when writing). |

---

## Index Entry (`0x20` = 32 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Relative payload offset from `base_offset`. Absolute offset is `base_offset + rel_offset`. |
| `0x04` | 4 | `uint32` | Uncompressed payload size in bytes. |
| `0x08` | 24 | `bytes` | Reserved / metadata (zero when writing). |

Entries are flat (`IsHierarchic = false`), assigned synthetic names `"{index:05d}.wav"`, and typed as `"audio"`.

---

## Validation Rules

- Archive length must be at least `0x34` bytes.
- Magic bytes at `0x00..0x04` must equal `b"GSD\x00"`.
- `count` must satisfy `0 < count <= 0x40000`.
- `index_end = 0x34 + count * 0x20` must not exceed archive length.
- `base_offset` must not exceed archive length.
- For every entry, `offset = base_offset + rel_offset` and `size` must satisfy `0 <= offset`, `0 <= size`, and `offset + size <= archive_length`.

---

## Archive Creation

Creates a new `GSD` archive:
1. Validate `0 < len(files) <= 0x40000`.
2. Read all input file payloads in order and verify `base_offset`, relative offsets, and sizes fit within `uint32`.
3. Set `base_offset = 0x34 + count * 0x20`.
4. Write the 52-byte header with `"GSD\0"`, `base_offset` at `0x08`, and `count` at `0x1C`.
5. Write `count` 32-byte index records with sequential relative offsets and payload sizes (remaining 24 bytes zeroed).
6. Write all raw payloads sequentially starting at `base_offset`.
