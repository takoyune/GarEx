# BlackRainbow CCF (.pak) Format Specification

## Overview

The `CCF` format is a flat, uncompressed audio archive container used by **BlackRainbow**. It stores an unnamed sequence of entry payloads preceded by a 4-byte ASCII signature (`CCf"`), a 32-bit entry count, and a table of 32-bit relative offsets.

- **Engine / Studio**: BlackRainbow
- **Tag**: `CCF`
- **Aliases**: `BLACKRAINBOW/CCF`
- **Default Extensions**: `.pak`
- **Read/Write**: Read and write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcCCF.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/BlackRainbow/ArcCCF.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------+
| Header (8 bytes):                                           |
|   0x00: magic = 'CCf"' (uint32 LE = 0x22664343)             |
|   0x04: count (int32 LE, 0 < count < 0x40000)               |
+-------------------------------------------------------------+
| Index Table (count * 4 bytes, starting at 0x08):            |
|   Entry 0: rel_offset (uint32 LE)                           |
|   Entry 1: rel_offset (uint32 LE)                           |
|   ...                                                       |
|   Entry count-1: rel_offset (uint32 LE)                     |
+-------------------------------------------------------------+
| Raw Entry Payloads (starting at base_offset = 8 + count*4): |
|   Contiguous uncompressed entry data                        |
+-------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b'CCf"'` (`0x22664343` little-endian). |
| `0x04` | `int32 LE` | `count` | Total number of entries. Must satisfy `0 < count < 0x40000` (262,144). |

---

## Index Table & Entries

The index table begins immediately after the header at byte offset `0x08` and occupies `count * 4` bytes. Each entry is represented by a single `uint32 LE` relative offset measured from `base_offset = 8 + count * 4`:

```text
abs_offset[i] = base_offset + rel_offset[i]
```

### Size Calculation

Entry sizes are derived implicitly from consecutive offsets and the total file size:

```text
size[i]       = abs_offset[i + 1] - abs_offset[i]   for 0 <= i < count - 1
size[count-1] = file_size - abs_offset[count - 1]
```

### Naming

Entry names are synthesized from the archive file stem and the 0-based entry index `i`:

```text
{base_name}#{i:04d}
```

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File length must be at least `8` bytes (header size); probing requires at least `12` bytes (header plus one index entry).
- `magic` must equal `b'CCf"'`.
- `count` must satisfy `0 < count < 0x40000`.
- `base_offset = 8 + count * 4` must be `<= file_size` (`< file_size` during probing).
- For every entry `i`:
  - `abs_offset[i] = base_offset + rel_offset[i] < file_size`.
  - For `i > 0`, `abs_offset[i] >= abs_offset[i - 1]` (offsets must be non-decreasing).
- Any violation raises `CorruptArchiveError` during `list_entries` or `read_entry`.
- During archive creation (`create`), `count` must satisfy `0 < count < 0x40000`, all relative offsets must fit within `uint32`, and the final entry must be non-empty so its start offset remains strictly less than the archive size.
