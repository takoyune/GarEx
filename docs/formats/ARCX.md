# ARCX (.arc) Format Specification

## Overview

The `ARCX` format is a hierarchical resource archive container supporting optional per-entry **Okumura 1989 LZSS** compression. Each archive begins with a 16-byte header containing the 4-byte ASCII signature `ARCX` and a 32-bit entry count, followed by a contiguous array of 128-byte (`0x80`) directory records and raw or compressed entry payloads.

- **Tag**: `ARCX`
- **Aliases**: `ARC/ARCX`
- **Default Extensions**: `.arc`
- **Hierarchical Paths**: Yes (`IsHierarchic = true`)
- **Read/Write**: Read and write (`can_write = True`; native creation writes uncompressed entries)
- **Upstream Reference**: [GARbro ArcARCX.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/ArcARCX.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (16 bytes, 0x00..0x0F):                                    |
|   0x00: magic = "ARCX" (uint32 LE = 0x58435241)                   |
|   0x04: count (int32 LE, 0 < count < 0x40000)                     |
|   0x08: reserved (8 bytes, zeroed when writing)                   |
+-------------------------------------------------------------------+
| Index Table (count * 0x80 bytes, starting at 0x10):               |
|   Entry 0 (128 bytes)                                             |
|   Entry 1 (128 bytes)                                             |
|   ...                                                             |
|   Entry count-1 (128 bytes)                                       |
+-------------------------------------------------------------------+
| Entry Payloads (starting at 0x10 + count * 0x80):                 |
|   Raw bytes (is_packed == 0) or LZSS stream (is_packed != 0)      |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"ARCX"` (`0x58435241` little-endian). |
| `0x04` | `int32 LE` | `count` | Number of entries. Must satisfy `0 < count < 0x40000` (262,144). |
| `0x08` | `byte[8]` | `reserved` | Unused by the reader; written as `0x00` bytes. |

---

## Index Entry Record (`0x80` / 128 bytes)

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `char[100]` | `name` | Null-terminated fixed-length path encoded in CP932 (Shift-JIS). |
| `+0x64` | `uint32 LE` | `offset` | Byte offset of the entry payload from the start of the file. |
| `+0x68` | `uint32 LE` | `size` | Stored (compressed if packed) payload size in bytes. |
| `+0x6C` | `uint32 LE` | `unpacked_size` | Uncompressed payload size in bytes. |
| `+0x70` | `byte[7]` | `reserved_0` | Unused by the reader; written as `0x00` bytes. |
| `+0x77` | `uint8` | `is_packed` | Non-zero if the payload is compressed with Okumura 1989 LZSS. |
| `+0x78` | `byte[8]` | `reserved_1` | Unused by the reader; written as `0x00` bytes. |

---

## Compression

When `is_packed != 0`, the payload is compressed using standard **Okumura 1989 LZSS** with a 4096-byte ring buffer (`frame_size = 0x1000`), initial write cursor `0xFEE` (`frame_init_pos = 0xFEE`), and zero-filled initial buffer (`frame_fill = 0x00`).

---

## Bounds & Validation

To safely reject corrupt, truncated, or malicious archives, the decoder enforces:

- File length must be at least `16` bytes (`0x10`).
- `magic` must equal `b"ARCX"`.
- `count` must satisfy `0 < count < 0x40000`.
- `data_start = 0x10 + count * 0x80` must not exceed `file_size`.
- For every entry:
  - If `size > 0`, `offset >= data_start` and `offset + size <= file_size`.
  - If `size == 0`, `offset <= file_size`.
  - When `is_packed != 0`, `unpacked_size` is bounded by the decoder's `max_size` limit before LZSS decompression.
- Any violation raises `CorruptArchiveError`.

---

## Creation

Native archive creation (`create`) writes valid `ARCX` archives with uncompressed payloads (`is_packed = 0`, `size == unpacked_size`), zero-filled reserved fields, and CP932-encoded entry paths up to 100 bytes. Relative path separators are normalized to `/`.
