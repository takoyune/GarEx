# Bishop BSA Format Specification

## Overview

The `BSA` format is an uncompressed hierarchical resource archive container used by **Bishop**. It stores a 16-byte header beginning with `BSAr` (`0x72415342` little-endian), followed by raw entry payloads and either a fixed-width directory index (v1) or an offset-based directory index with a NUL-terminated string table (v2/v3).

- **Developer / Engine**: Bishop
- **Tag**: `BSA`
- **Aliases**: `BISHOP/BSA`
- **Default Extensions**: `.bsa`
- **Hierarchical**: Yes (`IsHierarchic = true`, via `>` push / `<` pop directory records)
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcBSA.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Bishop/ArcBSA.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (16 bytes / 0x10):                                         |
|   0x00: magic = b"BSAr" (uint32 LE = 0x72415342)                  |
|   0x04: sub_magic (int16 LE, must equal ord('c') = 0x0063)        |
|   0x06: reserved (int16 LE, ignored on read; 0 on write)          |
|   0x08: version (int16 LE, 1 <= version <= 3)                     |
|   0x0A: count (int16 LE, 1 <= count <= 0x7FFF)                    |
|   0x0C: index_offset (uint32 LE, 0x10 <= index_offset < file_size)|
+-------------------------------------------------------------------+
| Raw Entry Payloads (typically starts at 0x10):                    |
|   Uncompressed bytes referenced by each file record's offset/size |
+-------------------------------------------------------------------+
| Directory Index Table (starts at index_offset):                   |
|   V1: count * 0x28 (40) bytes per record                          |
|   V2/V3: count * 0x0C (12) bytes per record + CP932 string table  |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `bytes[4]` | `magic` | Must equal `b"BSAr"` (`0x72415342` little-endian). |
| `0x04` | `int16 LE` | `sub_magic` | Must equal `ord('c')` (`0x0063`). |
| `0x06` | `int16 LE` | `reserved` | Ignored on read; written as `0`. |
| `0x08` | `int16 LE` | `version` | Archive version (`1`, `2`, or `3`). |
| `0x0A` | `int16 LE` | `count` | Number of directory records (including `>` and `<` markers). |
| `0x0C` | `uint32 LE` | `index_offset` | Absolute byte offset of the directory index table. |

---

## Directory Records

### Version 1 (`0x28` / 40 bytes per record)

| Relative Offset | Size | Type | Field | Description |
| --- | --- | --- | --- | --- |
| `0x00` | `0x20` (32) | `char[32]` | `name` | NUL-terminated CP932 record name. |
| `0x20` | `0x04` (4) | `uint32 LE` | `offset` | Absolute byte offset of payload (file records). |
| `0x24` | `0x04` (4) | `uint32 LE` | `size` | Uncompressed payload size in bytes (file records). |

### Version 2 / 3 (`0x0C` / 12 bytes per record + string table)

| Relative Offset | Size | Type | Field | Description |
| --- | --- | --- | --- | --- |
| `0x00` | `0x04` (4) | `int32 LE` | `name_offset` | Offset into the string table starting at `index_offset + count * 12`. |
| `0x04` | `0x04` (4) | `uint32 LE` | `offset` | Absolute byte offset of payload (file records). |
| `0x08` | `0x04` (4) | `uint32 LE` | `size` | Uncompressed payload size in bytes (file records). |

When `version > 1`, the decoder attempts the V2 layout first and falls back to the V1 layout if V2 parsing fails.

### Hierarchy Control Records

Both index versions represent subdirectories using special prefix characters in `name`:

- `>dirname`: push `dirname` onto the active directory stack.
- `<`: pop the most recent directory from the active stack (if non-empty).
- Any other name: emit a file entry prefixed by the active directory stack (joined with `/`).

---

## Creation (Write Support)

The native creator writes uncompressed hierarchical **BSA v2** archives:

1. Normalizes each input path (`\` → `/`, strips leading `/`), rejects empty names, NUL bytes, `.`/`..` segments, and segments starting with `>` or `<`.
2. Emits minimal `<` / `>` directory transition records between consecutive file paths.
3. Encodes all record names as NUL-terminated CP932 strings in the trailing string table.
4. Enforces `int16` record count limits (`1 <= count <= 0x7FFF`) and `uint32` limits on all offsets and sizes.
5. Writes the 16-byte header (`version = 2`), raw payloads starting at `0x10`, the V2 index table, and the CP932 filename table.

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File size must be at least `16` bytes (`0x10`).
- `magic` must equal `b"BSAr"` and `sub_magic` must equal `ord('c')`.
- `version` must be in `1..3` and `count` must be in `1..0x7FFF`.
- `index_offset` must satisfy `0x10 <= index_offset < file_size`.
- Index table size (`count * 0x28` for v1, `count * 0x0C` for v2) must fit within `file_size - index_offset`.
- For v2, `name_offset` must satisfy `0 <= name_offset < names_table_size`.
- Every record name must be non-empty; `>` records must have a non-empty directory segment.
- For every file entry: `offset <= file_size`, `size <= file_size - offset`, and if `size > 0`, `offset >= 0x10`.
- Any violation raises `CorruptArchiveError`.
