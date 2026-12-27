# AI5WIN Video Container (`VSD/AI5WIN`) Specification

## Overview

The `VSD/AI5WIN` format is a minimal container used by Silky's / elf's **AI5WIN** engine to wrap an embedded MPEG video stream (`.mpg`) with a variable-length header/metadata skip region.

- Canonical tag: `VSD/AI5WIN`
- Aliases: `VSD1`, `AI5WIN/VSD`
- File extension: `.vsd`
- Signature: `0x31445356` (`VSD1` in ASCII, little-endian `uint32`)
- Hierarchical paths: No
- Write support: No

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/elf/ArcVSD.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/elf/ArcVSD.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
| - Magic Signature (4 bytes): "VSD1" (0x31445356 LE)         |
| - Skip Length (uint32 LE)                                   |
+-------------------------------------------------------------+
| Skipped Metadata / Header Region (skip bytes at 0x08)       |
+-------------------------------------------------------------+
| Embedded MPEG Video Payload                                 |
| - Offset: 8 + skip                                          |
| - Size:   file_size - (8 + skip)                            |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | ASCII magic signature `VSD1` (`0x31445356` LE). |
| `0x04` | 4 | `uint32` | Number of bytes (`skip`) to skip immediately after the 8-byte header before the MPEG video stream begins. |

---

## Entry Naming & Type

Each `.vsd` container holds exactly one uncompressed entry:

- **Name**: `{archive_stem}.mpg` (derived from the archive filename without extension)
- **Type**: `"video"`
- **Offset**: `8 + skip`
- **Size**: `file_size - (8 + skip)`
- **Packed size**: `None` (raw slice, no compression or encryption)

---

## Validation Rules

1. `file_size >= 8` (must hold the 4-byte magic and 4-byte `skip` field).
2. Bytes `0x00..0x03` must equal `b"VSD1"`.
3. `skip` must not cause the payload offset to reach or exceed EOF:
   - `data_offset = 8 + skip`
   - `data_offset < file_size` (payload size `file_size - data_offset > 0`)
4. On `read_entry()`, verify `entry.size > 0` (or `>= 0` for explicit zero-length guards), `entry.offset >= 0`, and `entry.offset + entry.size <= file_size`; otherwise raise `CorruptArchiveError`.

> Note: The upstream C# reference checks only `skip >= file.MaxOffset` before computing `file.MaxOffset - (8 + skip)`, which can underflow when `file_size - 8 < skip < file_size`. GarEx's native decoder enforces `8 + skip < file_size` to reject truncated or zero-payload headers cleanly.
