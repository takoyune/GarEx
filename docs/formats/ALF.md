# Eushully ALF (`.alf`) Format Specification

## Overview

The `ALF` format is the resource archive container used by **Eushully** and its subsidiaries across System 3 and System 4 titles. Unlike self-contained archive formats, an `.alf` file stores only raw entry payloads; its directory table is kept in a companion index file in the same directory.

- **Engine**: Eushully System 3 / System 4
- **Tag**: `ALF`
- **Aliases**: `EUSHULLY/ALF`
- **Default Extensions**: `.alf`
- **Contained Formats**: `AGF`, `WAV`, `AOG/SYS3`, `SCR`
- **Upstream Reference**: [GARbro ArcALF.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Eushully/ArcALF.cs)

---

## Companion Index Lookup

When opening `<name>.alf`, candidate index files in the same directory are checked in order:

1. `sys4ini.bin`
2. `sys3ini.bin`
3. `<name>.AAI`

The archive filename is matched case-insensitively against the archive table inside the parsed index.

---

## Index File Variants

Each companion index begins with a 4-byte ASCII signature:

| Signature | Compression | Header Offset | Structure |
|---|---|---|---|
| `S4AC` | Okumura 1989 LZSS | `0x114` | `uint32 packed_size` at `0x114`, followed by `packed_size` LZSS bytes |
| `S4IC` | Okumura 1989 LZSS | `0x134` | `uint32 packed_size` at `0x134`, followed by `packed_size` LZSS bytes |
| `S3IC` | Okumura 1989 LZSS | `0x134` | `uint32 packed_size` at `0x134`, followed by `packed_size` LZSS bytes |
| `S3IN` | None (raw) | `0x12C` | Uncompressed index table starting directly at `0x12C` |

LZSS decompression uses standard Okumura 1989 parameters (`frame_size = 0x1000`, `frame_init_pos = 0xFEE`, `frame_fill = 0x00`).

---

## Uncompressed Index Table Layout

All integers are little-endian:

1. **`arc_count`** (`int32`): Number of archive files listed in the table.
2. **Archive Name Table** (`arc_count` × `0x100` bytes):
   - Fixed `0x100`-byte buffers containing null-terminated CP932 archive filenames.
3. **`file_count`** (`int32`): Total number of entry records across all archives.
4. **Entry Table** (`file_count` × `0x50` bytes):

| Offset | Type | Size | Field | Description |
|---|---|---|---|---|
| `+0x00` | `char[0x40]` | 64 | `name` | Null-terminated CP932 entry filename. `"@"` denotes a skipped/deleted slot. |
| `+0x40` | `int32` | 4 | `arc_id` | Zero-based index into the Archive Name Table (`0 <= arc_id < arc_count`). |
| `+0x44` | `int32` | 4 | `file_num` | Internal file sequence number (unused for extraction). |
| `+0x48` | `uint32` | 4 | `offset` | Byte offset within the target `.alf` archive. |
| `+0x4C` | `uint32` | 4 | `size` | Raw payload size in bytes. |

---

## Payload Storage

Entries are stored uncompressed inside the `.alf` file at `[offset, offset + size)`.

---

## Validation & Security Rules

- `arc_count` and `file_count` must be strictly positive and bounded (`<= 0x40000`).
- `packed_size` for `S4AC`, `S4IC`, and `S3IC` must be non-zero and fit within the index file.
- `arc_id` must satisfy `0 <= arc_id < arc_count`.
- Every returned entry's `offset + size` must fit within the `.alf` archive length.
- Parsed index tables are cached per `BinaryReader` instance (`reader.cache`), never on format singletons.
- Any truncated header, unknown signature, invalid count, out-of-range `arc_id`, corrupt LZSS stream, or out-of-bounds entry raises `CorruptArchiveError`.
