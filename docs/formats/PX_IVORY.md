# Ivory PX/IVORY Format Specification

## Overview

The `PX/IVORY` format is a flat audio archive container used by **Ivory** games. It starts with an 8-byte `fPX ` header containing the magic signature and the total archive file size, followed by a sequence of `cTRK` track chunks. Each `cTRK` chunk is exposed as an audio entry named `<base_name>#<num>.trk`.

- **Developer / Engine**: Ivory
- **Tag**: `PX/IVORY`
- **Aliases**: *(none)*
- **Default Extension**: `.px`
- **Read/Write**: Read-only (`can_write = False`)
- **Upstream Reference**: [GARbro ArcPX.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Ivory/ArcPX.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Archive Header (8 bytes):                                         |
|   0x00: magic = "fPX " (4 bytes ASCII, 0x20585066 LE)             |
|   0x04: total_size (uint32 LE; must equal exact file size)        |
+-------------------------------------------------------------------+
| Sequence of cTRK Chunks (starting at offset 0x08):                |
|   Repeated while offset < file_size and magic == "cTRK":          |
|     +0x00: magic = "cTRK" (4 bytes ASCII)                         |
|     +0x04: chunk_size (uint32 LE; total chunk size; non-zero)     |
|     +0x08: track_num (int32 LE; formatted with D4 in entry name)  |
|     +0x0C: remaining track payload bytes (chunk_size - 12 bytes)  |
+-------------------------------------------------------------------+
```

---

## Archive Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"fPX "` (`0x20585066` LE). |
| `0x04` | `uint32 LE` | `total_size` | Total archive size in bytes; must equal the exact length of the file (`file.MaxOffset`). |

---

## `cTRK` Chunk & Track Entries

Starting at byte offset `0x08`, chunks are scanned sequentially while `offset < file_size`:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `char[4]` | `magic` | Chunk identifier `b"cTRK"`. A non-matching tag (or fewer than 4 remaining bytes) terminates chunk scanning. |
| `+0x04` | `uint32 LE` | `chunk_size` | Total byte length of this `cTRK` chunk, including the 12-byte chunk header. Must be `>= 12` and fit within the remaining file bytes. |
| `+0x08` | `int32 LE` | `track_num` | Signed 32-bit track number used to format the entry name. |
| `+0x0C` | `uint8[]` | `payload` | Remaining track bytes inside the chunk. |

### Entry Metadata

- **Name**: `f"{base_name}#{track_num:D4}.trk"`, where `base_name` is the archive filename without its extension (`Path.stem`) and `track_num` is formatted with at least four zero-padded decimal digits (preserving a leading `-` before the padded digits for negative values, matching .NET `D4`).
- **Type**: `"audio"`
- **Offset**: `chunk_offset` (the extracted entry includes the `cTRK` chunk header itself).
- **Size**: `chunk_size` (read from `chunk_offset + 0x04`).

---

## Encryption & Compression

The `PX/IVORY` archive layer has **no encryption** and **no compression**. Track chunks are extracted verbatim.

---

## Write Support

Read-only (`can_write = False`). The upstream format marks `CanWrite = false`.

---

## Bounds & Validation

- File size must be at least `8` bytes and start with `b"fPX "`.
- `total_size` at offset `0x04` must equal the exact file size.
- While scanning chunks from offset `0x08`, encountering fewer than `4` remaining bytes or a magic other than `b"cTRK"` stops scanning.
- A `cTRK` chunk with fewer than `12` bytes remaining raises `CorruptArchiveError`.
- `chunk_size` must satisfy `12 <= chunk_size <= file_size - offset`, preventing zero-length infinite loops and out-of-bounds reads.
- Entry count is capped at `0x10000` (`65,536`) tracks.
- At least one valid `cTRK` entry must be present; otherwise `CorruptArchiveError` is raised.
- Entry reads verify `0 <= offset <= file_size` and `0 <= size <= file_size - offset`.
