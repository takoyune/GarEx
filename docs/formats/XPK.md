# KAG System Resource Archive (`XPK`) Specification

## Overview

The `XPK` format (`XPK1\x1A`) is a hierarchical resource archive container used by KiriKiri / KAG System games. It stores a short signature header followed by a tagged big-endian directory table containing entry offsets, compressed/uncompressed sizes, and null-terminated filenames.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/KiriKiri/ArcXPK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/KiriKiri/ArcXPK.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Optional MZ / PE Executable Stub (self-extracting archives) |
+-------------------------------------------------------------+
| Header (10 bytes at base_offset):                           |
| - Magic Signature: "XPK1\x1A" (5 bytes)                     |
| - Reserved / Header Field (5 bytes, +0x05..+0x09)           |
+-------------------------------------------------------------+
| Entry Count (5 bytes at base_offset + 10):                  |
| - Tagged uint32: 0x04 + uint32 BE                           |
+-------------------------------------------------------------+
| Directory Entries (count variable-length records):          |
|   - offset        (0x04 + uint32 BE, relative to base)      |
|   - size          (0x04 + uint32 BE)                        |
|   - unpacked_size (0x04 + uint32 BE)                        |
|   - reserved      (2 bytes, skipped)                        |
|   - name          (null-terminated CP932/ASCII C-string)    |
+-------------------------------------------------------------+
| Entry Payloads (raw bytes referenced by entry.offset/size)  |
+-------------------------------------------------------------+
```

---

## Tagged Integer Encoding

Every numeric directory field uses a 5-byte big-endian tagged representation:

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 1 | `uint8` | Type tag, must equal `0x04`. |
| `0x01` | 4 | `uint32 BE` | Unsigned 32-bit integer value. |

Any tag byte other than `0x04` invalidates the archive.

---

## Header & Directory Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 5 | `bytes` | Magic signature `b"XPK1\x1a"` (`0x58 0x50 0x4B 0x31 0x1A`). |
| `0x05` | 5 | `bytes` | Skipped header field before the index; non-zero on write for SFX scanning compatibility. |
| `0x0A` | 5 | `tagged uint32` | Number of archive entries (`count`). Must satisfy `0 < count < 0x40000`. |

Each directory entry immediately follows the previous record:

| Field | Size | Type | Description |
|---|---|---|---|
| `offset` | 5 | `tagged uint32` | Byte offset relative to `base_offset` (actual offset is `base_offset + offset`). |
| `size` | 5 | `tagged uint32` | Stored payload size in bytes. |
| `unpacked_size` | 5 | `tagged uint32` | Uncompressed payload size in bytes. |
| `reserved` | 2 | `int16` | Reserved/unused field (zero-filled on write). |
| `name` | variable | `cstring` | Null-terminated entry path (CP932/ASCII). Backslashes are normalized to `/`. |

---

## Container Properties & Embedded SFX Archives

- Hierarchical archive (`/` path separators in entry names).
- If the file begins with `MZ` (`0x5A4D`), the parser inspects the PE section table to locate `b"XPK1\x1a"` in `.rsrc` or aligned to `0x10` in the PE overlay (requiring the 4 bytes immediately following the signature to be non-zero).
- Entry payloads are read directly as raw bytes (`[offset : offset + size]`). If `unpacked_size != size`, `packed_size` is set to `size` and `size` reports `unpacked_size`.

---

## Validation Rules

1. File length must be at least 10 bytes (header) plus 5 bytes (entry count).
2. Signature at `base_offset` must equal `b"XPK1\x1a"`.
3. Every tagged integer must start with tag byte `0x04`.
4. `0 < count < 0x40000`.
5. Entry names must be null-terminated within 1024 bytes and non-empty.
6. Every entry must satisfy `offset <= file_size` and `size <= file_size - offset` (allowing zero-length entries at EOF).

---

## Writing (`XPK`)

Creation writes standalone `XPK1` archives:
- Requires `0 < count < 0x40000`.
- Writes `b"XPK1\x1a"`, a non-zero tagged header field (`0x04 00 00 00 01`), and the tagged entry count.
- Normalizes entry paths to forward slashes without leading `/`, encodes names as CP932, and rejects embedded null bytes or names of length >= 1024 bytes.
- Stores `unpacked_size == size`, reserved bytes `0x0000`, and sequential raw payloads immediately following the directory table.
