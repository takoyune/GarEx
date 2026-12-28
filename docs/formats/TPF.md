# Giga / Nexas TPF Format Specification

## Overview

The `TPF` format is a resource archive container used by **Giga / Nexas** (`.tpf` files). It begins with the 8-byte ASCII magic `"TPF FILE"`, followed by a count of fixed 48-byte (`0x30`) directory records. Entry payloads may be stored uncompressed, LZSS-compressed, or Huffman-then-LZSS-compressed.

- **Developer / Engine**: Giga / Nexas
- **Tag**: `TPF`
- **Aliases**: *(none)*
- **Default Extension**: `.tpf`
- **Read/Write**: Read-only (`can_write = False`)
- **Upstream Reference**: [GARbro ArcTPF.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Nexas/ArcTPF.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (16 bytes / 0x10):                                         |
|   0x00: signature = "TPF " (uint32 LE = 0x20465054)               |
|   0x04: magic2 = "FILE" (ASCII 4 bytes)                           |
|   0x08: reserved (uint32 LE)                                      |
|   0x0C: count (int32 LE, 0 < count < 0x40000)                     |
+-------------------------------------------------------------------+
| Directory Index Table (starting at 0x10, 0x30 bytes per record):  |
|   +0x00: name (char[0x20], null-terminated CP932)                 |
|   +0x20: reserved (byte[3])                                       |
|   +0x23: compression (uint8)                                      |
|   +0x24: offset (uint32 LE)                                       |
|   +0x28: interim_size (uint32 LE)                                 |
|   +0x2C: unpacked_size (uint32 LE)                                |
+-------------------------------------------------------------------+
| Entry Payloads:                                                   |
|   Stored consecutively; size = next_record.offset - entry.offset  |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `uint32 LE` | `signature` | Must equal `0x20465054` (`b"TPF "`). |
| `0x04` | `char[4]` | `magic2` | Must equal `b"FILE"`. |
| `0x08` | `uint32 LE` | `reserved` | Unused by the reader. |
| `0x0C` | `int32 LE` | `count` | Number of directory records. Must satisfy `0 < count < 0x40000`. |

---

## Directory Record (`0x30` bytes)

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[0x20]` | `name` | Fixed-length null-terminated filename (CP932). Backslashes are normalized to `/`. |
| `0x20` | `byte[3]` | `reserved` | Reserved bytes. |
| `0x23` | `uint8` | `compression` | Compression mode (see below). |
| `0x24` | `uint32 LE` | `offset` | Absolute byte offset of the entry payload from start of archive. |
| `0x28` | `uint32 LE` | `interim_size` | Intermediate payload size between Huffman and LZSS stages (mode `2`). |
| `0x2C` | `uint32 LE` | `unpacked_size` | Expected decompressed payload size in bytes. Records with `0` are skipped. |

### Packed Size Calculation

For each record with `unpacked_size != 0`, its stored size is derived from the `offset` field of the immediately following record at `index_offset + 0x30 + 0x24`:

```text
size = next_record.offset - entry.offset
```

Accordingly, the archive must contain a sentinel record (either as the final counted entry with `unpacked_size == 0`, or immediately after the `count` counted records) whenever a preceding entry has `unpacked_size != 0`.

---

## Compression Modes

| Value | Behavior |
| --- | --- |
| `0` | Uncompressed raw bytes. |
| `1` | LZSS-compressed stream (4096-byte ring buffer, init pos `0xFEE`, fill `0x00`). |
| `2` | Huffman-compressed stream wrapping an LZSS-compressed stream (Huffman decoded first to `interim_size` bytes, then LZSS decoded to `unpacked_size` bytes). |
| `> 2` | Treated as raw passthrough (no decompression applied). |

---

## Bounds & Validation

- File size must be at least `16` bytes (`0x10`).
- Magic bytes at `0x00..0x07` must equal `b"TPF FILE"`.
- `count` must satisfy `0 < count < 0x40000` and `0x10 + count * 0x30 <= file_size`.
- Entries with `unpacked_size == 0` are omitted from the directory listing.
- For every non-empty entry:
  - `name` must be non-empty after trimming nulls.
  - The following record's `offset` field (`next_offset_pos + 4`) must lie within `file_size`.
  - `next_offset >= entry.offset` (no underflow/wraparound).
  - `entry.offset >= index_end` when `size > 0` (cannot overlap header/index).
  - `entry.offset <= file_size` and `size <= file_size - entry.offset`.
- Decompression enforces `DEFAULT_MAX_DECOMPRESS_SIZE` for `interim_size` and `unpacked_size`, and validates Huffman tree bounds (`TreeSize = 512`).
- Any violation raises `CorruptArchiveError`.
