# Circus CRM (.crm) Format Specification

## Overview

The `CRM` format is a flat resource archive used by **Circus** visual novels (such as image/CRX bundles). It begins with a 16-byte header carrying the ASCII signature `CRXB` and entry count, followed by a fixed-stride directory table whose entries store absolute offsets and null-terminated filenames. Entry sizes are derived from the sorted offset table.

- **Engine**: Circus
- **Tag**: `CRM`
- **Aliases**: `CIRCUS/CRM`, `CRXB`
- **Default Extensions**: `.crm`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcCRM.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Circus/ArcCRM.cs)

---

## Binary Layout

```text
+-----------------------------------------------------------------+
| Archive Header (0x10 / 16 bytes):                               |
|   0x00..0x03: magic = "CRXB" (uint32 LE 0x42585243)             |
|   0x04..0x07: reserved (uint32 LE, written as 0)                |
|   0x08..0x0B: count (int32 LE, 1..0x40000)                      |
|   0x0C..0x0F: reserved (uint32 LE, written as 0)                |
+-----------------------------------------------------------------+
| Directory Table (count * 0x20 bytes, starting at 0x10):         |
|   Entry i (0x20 / 32 bytes):                                    |
|     +0x00..+0x03: offset (uint32 LE, absolute file offset)      |
|     +0x04..+0x07: reserved (uint32 LE, written as 0)            |
|     +0x08..+0x1F: name (char[0x18], null-terminated CP932)      |
+-----------------------------------------------------------------+
| Entry Data Region (starting at 0x10 + count * 0x20):            |
|   Raw uncompressed entry payloads addressed by directory offset |
+-----------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"CRXB"` (little-endian `uint32` `0x42585243`). |
| `0x04` | `uint32 LE` | `reserved0` | Unused by the reader; written as `0`. |
| `0x08` | `int32 LE` | `count` | Number of directory entries. Must satisfy `1 <= count <= 0x40000`. |
| `0x0C` | `uint32 LE` | `reserved1` | Unused by the reader; written as `0`. |

---

## Directory Entries & Size Derivation

Each of the `count` directory entries occupies `0x20` bytes starting at `0x10`:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint32 LE` | `offset` | Absolute byte offset of entry data in the archive (`index_end <= offset <= file_size`). |
| `+0x04` | `uint32 LE` | `reserved` | Unused by the reader; written as `0`. |
| `+0x08` | `char[0x18]` | `name` | Null-terminated CP932 (Shift-JIS) filename, up to 24 bytes. |

The directory does not store explicit entry sizes. Instead, unique offsets are sorted in ascending order:

- For each offset `o_k` before the last, `size(o_k) = o_{k+1} - o_k`.
- For the last offset `o_last`, `size(o_last) = file_size - o_last`.

---

## Bounds & Validation

The decoder enforces strict bounds checks and raises `CorruptArchiveError` on invalid input:

- File size must be at least `0x10` bytes.
- First 4 bytes must equal `b"CRXB"`.
- `count` at offset `0x08` must satisfy `1 <= count <= 0x40000`.
- `index_end = 0x10 + count * 0x20` must not exceed `file_size`.
- Every directory entry must have:
  - `index_end <= offset <= file_size`.
  - A non-empty filename in the `0x18`-byte field (before the first NUL byte).
- `read_entry` rejects negative offsets/sizes and any range where `offset + size > file_size`.

---

## Archive Creation

When creating a `.crm` archive:

- Input file count must satisfy `1 <= count <= 0x40000`; otherwise `ValueError` is raised.
- Each entry name is encoded as CP932 and must be non-empty and at most `0x18` (24) bytes; otherwise `ValueError` is raised.
- Total archive size must fit within `uint32` (`<= 0xFFFFFFFF`); otherwise `ValueError` is raised.
- Payloads are stored sequentially immediately after the directory table with zero-filled reserved header/entry fields.
