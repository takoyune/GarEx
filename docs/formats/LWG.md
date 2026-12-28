# Liar-soft LWG Image Archive (`LWG`) Specification

## Overview

The `LWG` format is a flat, uncompressed image archive used by **Liar-soft** titles to bundle `.wcg` image layers with their canvas positioning metadata (`PosX`, `PosY`, `BPP`). It starts with the 4-byte little-endian signature `0x0001474C` (`LG\x01\x00`).

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Liar/ArcLWG.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Liar/ArcLWG.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (24 bytes at 0x00):                                  |
| - Signature: 0x0001474C (4 bytes, "LG\x01\x00" LE)          |
| - Height (uint32 LE)                                        |
| - Width (uint32 LE)                                         |
| - Entry Count (int32 LE)                                    |
| - Reserved / Unknown (uint32 LE)                            |
| - Directory Size (uint32 LE, bytes starting at 0x18)        |
+-------------------------------------------------------------+
| Directory Table (dir_size bytes at 0x18):                   |
|   Repeated `count` times:                                   |
|   - PosX (int32 LE, 4 bytes)                                |
|   - PosY (int32 LE, 4 bytes)                                |
|   - BPP (uint8, 1 byte)                                     |
|   - Relative Offset (uint32 LE, 4 bytes, from data_offset)  |
|   - Size (uint32 LE, 4 bytes)                               |
|   - Name Length (uint8, 1 byte)                             |
|   - Name Bytes (Name Length bytes, Shift-JIS / CP932)       |
+-------------------------------------------------------------+
| Data Section Header (4 bytes at 0x18 + dir_size):           |
| - Data Size (uint32 LE, total payload region size)          |
+-------------------------------------------------------------+
| Payload Data (data_size bytes at 0x18 + dir_size + 4)       |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Signature `0x0001474C` (`b"LG\x01\x00"` little-endian). |
| `0x04` | 4 | `uint32` | Canvas height in pixels. |
| `0x08` | 4 | `uint32` | Canvas width in pixels. |
| `0x0C` | 4 | `int32` | Number of directory entries (`count`). Must satisfy `0 < count < 0x40000`. |
| `0x10` | 4 | `uint32` | Reserved/unused field (0 when written). |
| `0x14` | 4 | `uint32` | Byte length of the directory table (`dir_size`). |

---

## Directory Entry Fields

Each directory entry is variable-length (`18 + name_length` bytes):

| Offset | Size | Type | Description |
|---|---|---|---|
| `+0x00` | 4 | `int32` | Layer X coordinate (`PosX`). |
| `+0x04` | 4 | `int32` | Layer Y coordinate (`PosY`). |
| `+0x08` | 1 | `uint8` | Bits per pixel (`BPP`). |
| `+0x09` | 4 | `uint32` | Entry payload offset relative to `data_offset = 24 + dir_size + 4`. |
| `+0x0D` | 4 | `uint32` | Entry payload size in bytes. |
| `+0x11` | 1 | `uint8` | Byte length of the stored entry name (`name_length`). |
| `+0x12` | `name_length` | `bytes` | Entry name string (without extension). |

Entries are exposed as `{name}.wcg` with type `image` and `packed_size = None`. Zero-sized entries are skipped during listing, matching the upstream opener.

---

## Validation Rules

1. `file_size >= 28` (24-byte header + 4-byte `data_size` field).
2. Signature bytes at `0x00..0x04` must equal `b"LG\x01\x00"` (`0x0001474C` LE).
3. `0 < count < 0x40000`.
4. `dir_end = 24 + dir_size` must satisfy `dir_end + 4 <= file_size`.
5. `data_offset = dir_end + 4`, and `data_offset + data_size <= file_size`.
6. Each directory entry must stay within `dir_end` (`cur_offset + 18 + name_length <= dir_end`).
7. Non-empty entries must satisfy `data_offset <= entry_offset` and `entry_offset + entry_size <= data_offset + data_size`.
8. At least one non-empty valid entry must be present in the archive.
