# YOX ADV+++ DAT/YOX (.dat) Format Specification

## Overview

The `DAT/YOX` format is a flat, nameless resource archive container used by the **YOX ADV+++ engine**. Archives begin with a `YOX\0` header pointing to an index table of either 8-byte or 16-byte entry records. Individual payloads may be stored raw or wrapped in a `YOX\0` sub-header containing a zlib-compressed stream.

- **Developer / Engine**: YOX ADV+++
- **Tag**: `DAT/YOX`
- **Aliases**: `YOX`
- **Default Extensions**: `.dat`
- **Read/Write**: Read/Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcYOX.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Yox/ArcYOX.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (16 bytes, 0x10):                                          |
|   0x00: magic = "YOX\0" (uint32 LE = 0x00584F59)                  |
|   0x04: reserved (uint32 LE, written as 0)                        |
|   0x08: index_offset (uint32 LE)                                  |
|   0x0C: count (int32 LE, 0 < count < 0x40000)                     |
+-------------------------------------------------------------------+
| Index Table (starting at index_offset):                           |
|   8-byte records (preferred):   offset (u32), size (u32)          |
|   16-byte records (fallback):   offset (u32), size (u32), pad[8]  |
+-------------------------------------------------------------------+
| Entry Payloads:                                                   |
|   Either raw bytes, or a YOX sub-chunk:                           |
|     +0x00: magic = "YOX\0" (4 bytes)                              |
|     +0x04: flags (uint32 LE; bit 1 (0x02) = zlib compressed)      |
|     +0x08: unpacked_size (uint32 LE)                              |
|     +0x0C: reserved (uint32 LE, written as 0)                     |
|     +0x10: zlib stream (size - 0x10 bytes)                        |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"YOX\x00"` (`0x00584F59` little-endian). |
| `0x04` | `uint32 LE` | `reserved` | Unused by the reader; written as zero during creation. |
| `0x08` | `uint32 LE` | `index_offset` | Byte offset to the start of the index table. |
| `0x0C` | `int32 LE` | `count` | Number of archive entries. Must satisfy `0 < count < 0x40000` (262,144). |

---

## Index Table

The index table contains `count` consecutive records starting at `index_offset`. The reader attempts 8-byte records first; if any record fails validation (zero size or invalid placement), it retries using 16-byte records.

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint32 LE` | `offset` | Byte offset of the entry payload from the start of the archive. |
| `+0x04` | `uint32 LE` | `size` | Byte length of the entry payload in the archive (must be `> 0`). |
| `+0x08` | `byte[8]` | `reserved` | Present only in the 16-byte record variant; ignored by the reader. |

Because the format stores no filenames, entries are named by their zero-padded 5-digit index (`00000`, `00001`, ...). When a known file signature is detected on the raw or decompressed payload, the corresponding extension is appended (for example `00000.png` or `00001.ogg`).

---

## Compression & Sub-Chunks

If an entry payload starts with `b"YOX\x00"`:

- A 32-bit little-endian `flags` field is read at `+0x04`.
- If `(flags & 2) != 0`, the entry is a zlib-compressed sub-chunk:
  - `unpacked_size` is read from `+0x08`.
  - The compressed zlib stream begins at `offset + 0x10` with length `size - 0x10`.
  - The reader exposes `offset = entry_offset + 0x10`, `packed_size = entry_size - 0x10`, and `size = unpacked_size`.
- If `(flags & 2) == 0`, the entry is returned raw without decompression.

---

## Content Type Detection

Common binary signatures (PNG, BMP, JPEG, GIF, DDS, Ogg, WAV/RIFF, FLAC, MP3) are inspected on raw entry bytes (or on the decompressed bytes for packed `YOX\0` entries) to assign entry extensions and types (`image`, `audio`, or `unknown`).

---

## Creation Notes

When creating a `DAT/YOX` archive:

- Entry count must be in `[1, 0x3FFFF]`.
- The header is written with `index_offset = 0x10` and `reserved = 0`.
- The index table uses 8-byte `(offset, size)` records.
- Every entry is wrapped in a `YOX\0` packed sub-chunk (`flags = 2`, zlib-compressed), which guarantees every record has a non-zero archive size (including empty source files).
- All offsets and sizes must fit in 32-bit unsigned integers (`<= 0xFFFFFFFF`).

---

## Bounds & Validation

To safely reject corrupt, truncated, or malicious archives, the decoder enforces:

- File length must be at least `0x10` bytes.
- `magic` must equal `b"YOX\x00"`.
- `count` must satisfy `0 < count < 0x40000`.
- `index_offset` must satisfy `0x10 <= index_offset < file_size`.
- Both 8-byte and 16-byte index attempts verify:
  - `index_offset + count * record_size <= file_size`.
  - Each entry has `size > 0`, `offset >= 0x10`, `offset <= file_size`, and `size <= file_size - offset`.
  - No entry payload overlaps the index table `[index_offset, index_offset + count * record_size)`.
- For packed `YOX\0` entries:
  - Archive payload size must be strictly greater than `0x10`.
  - `unpacked_size` must be within `[0, DEFAULT_MAX_DECOMPRESS_SIZE]`.
  - Decompression runs through `safe_zlib_decompress()` bounded by `unpacked_size` (or `DEFAULT_MAX_DECOMPRESS_SIZE` when `unpacked_size == 0`, rejecting non-empty output).
- Any violation raises `CorruptArchiveError`.
