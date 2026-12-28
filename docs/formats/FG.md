# FrontWing Multi-Layer Image Archive (`FG`) Specification

## Overview

The `FG` format is a flat, uncompressed multi-layer image archive used by **FrontWing** titles. It begins with the 4-byte ASCII signature `FWGI` (`0x49475746` little-endian), followed by a sequence of fixed-stride (`0x1AC`-byte) layer records and raw layer payloads (typically BMP images).

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/FrontWing/ArcFG.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/FrontWing/ArcFG.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (4 bytes at 0x00):                                   |
| - Signature: b"FWGI" (0x49475746 uint32 LE)                 |
+-------------------------------------------------------------+
| Layer Directory (starting at offset 0x04):                  |
|   Repeated while offset < file_size and marker == 1:        |
|   - Each record is 0x1AC (428) bytes                        |
+-------------------------------------------------------------+
| Layer Payload Data (referenced by offset + 4, size)         |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Signature `0x49475746` (`b"FWGI"` little-endian). |

---

## Directory Entry Fields

Each directory entry record is `0x1AC` (428) bytes starting at `index_offset` (initially `0x04`):

| Offset | Size | Type | Description |
|---|---|---|---|
| `+0x00` | 4 | `int32` | Entry presence marker. Directory scanning stops when this value is not `1`. |
| `+0x04` | 4 | `bytes` | Unknown / reserved. |
| `+0x08` | 4 | `int32` | Layer canvas X offset (`OffsetX`). |
| `+0x0C` | 4 | `int32` | Layer canvas Y offset (`OffsetY`). |
| `+0x10` | 8 | `bytes` | Unknown / reserved. |
| `+0x18` | 4 | `uint32` | Layer width in pixels (`Width`). |
| `+0x1C` | 4 | `uint32` | Layer height in pixels (`Height`). |
| `+0x20` | `0x104` | `bytes` | Null-terminated layer path/name (`MAX_PATH` = 260 bytes, CP932/Shift-JIS). Stored using its basename only. |
| `+0x124` | 4 | `uint32` | Payload offset relative to byte `0x04` (`entry.offset = raw_offset + 4`). |
| `+0x128` | 4 | `uint32` | Payload size in bytes (`entry.size`). |
| `+0x12C` | `0x80` | `bytes` | Remaining record data / padding up to `0x1AC`. |

Entries are exposed with `type = "image"`, `packed_size = None`, and `BPP = 32` recorded in the stateless `reader.cache` metadata map.

---

## Validation Rules

1. `file_size >= 4` and signature bytes at `0x00..0x04` must equal `b"FWGI"`.
2. While `index_offset < file_size`:
   - If fewer than 4 bytes remain and no entries have been parsed, raise `CorruptArchiveError`.
   - Read `marker` (`int32` LE); if `marker != 1`, stop scanning.
   - Require `index_offset + 0x1AC <= file_size`.
   - Require a non-empty decoded entry basename.
   - Require `abs_offset = rel_offset + 4` to satisfy `4 <= abs_offset <= file_size` and `abs_offset + size <= file_size`.
3. At least one valid entry must be present.
4. `read_entry` rejects negative sizes and ranges extending beyond `reader.length`.
