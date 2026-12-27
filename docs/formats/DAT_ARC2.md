# C's ware DAT/ARC2 (.arc / .dat) Format Specification

## Overview

The `DAT/ARC2` format is a flat resource archive container used by **C's ware** (e.g. *GLO-RI-A ~Kindan no Ketsuzoku~*). It consists of a 12-byte header with the `arc2` signature, an index table of 32-byte entry records located at `index_offset`, and entry payloads that may be either raw or encrypted with a per-entry Fibonacci additive 32-bit key stream.

- **Developer**: C's ware
- **Tag**: `DAT/ARC2`
- **Aliases**: `CSWARE/ARC2`
- **Default Extensions**: `.dat`, `.arc`
- **Read/Write**: Read/Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcARC2.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/CsWare/ArcARC2.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (12 bytes, 0x0C):                                          |
|   0x00: magic = "arc2" (uint32 LE = 0x32637261)                   |
|   0x04: count (int32 LE, 0 < count < 0x40000)                     |
|   0x08: index_offset (uint32 LE)                                  |
+-------------------------------------------------------------------+
| Index Table (count * 32 bytes, starting at index_offset):         |
|   Entry 0: name[16], offset (u32), size (u32), key1 (u32), key2   |
|   Entry 1: name[16], offset (u32), size (u32), key1 (u32), key2   |
|   ...                                                             |
|   Entry count-1: ...                                              |
+-------------------------------------------------------------------+
| Entry Payloads (referenced by offset and size):                   |
|   Raw if (key1 | key2) == 0, else encrypted with Fibonacci u32    |
|   additive key stream.                                            |
+-------------------------------------------------------------------+
```

Note: The index table may appear either immediately after the header or after the entry payloads; the reader follows `index_offset` from the header.

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"arc2"` (`0x32637261` little-endian). |
| `0x04` | `int32 LE` | `count` | Number of directory records. Must satisfy `0 < count < 0x40000` (262,144). |
| `0x08` | `uint32 LE` | `index_offset` | Byte offset from the start of the file to the index table. |

---

## Index Table

Each record in the index table is `0x20` (32) bytes:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `char[0x10]` | `name` | Null-padded / null-terminated filename (CP932 / ASCII, max 16 bytes). |
| `+0x10` | `uint32 LE` | `offset` | Byte offset of the entry payload from the start of the file. |
| `+0x14` | `uint32 LE` | `size` | Entry payload size in bytes. |
| `+0x18` | `uint32 LE` | `key1` | First seed word for the Fibonacci additive cipher (`0` if unused). |
| `+0x1C` | `uint32 LE` | `key2` | Second seed word for the Fibonacci additive cipher (`0` if unused). |

Duplicate filenames appearing later in the index table are ignored after the first occurrence, matching upstream behavior.

---

## Payload Decryption

If `(key1 | key2) == 0`, the payload is stored unencrypted and read directly.

Otherwise, the payload length is rounded up to a multiple of 4 bytes (`(size + 3) & ~3`). Treating the buffer as little-endian unsigned 32-bit words, each word is decrypted as follows (with all arithmetic modulo `2^32`):

```text
key_sum = (key1 + key2) & 0xFFFFFFFF
plain_word = (cipher_word - key_sum) & 0xFFFFFFFF
key1 = key2
key2 = key_sum
```

After decrypting all 32-bit words, the buffer is truncated to `size` bytes.

---

## Creation Notes

When creating a `DAT/ARC2` archive:

- Entry count must be in `[1, 0x3FFFF]`.
- Each entry name must be non-empty, unique, contain no NUL bytes, and encode to at most `0x10` (16) bytes in `cp932`.
- The index table is placed immediately after the 12-byte header (`index_offset = 0x0C`).
- Payloads are stored unencrypted (`key1 = 0`, `key2 = 0`) immediately following the index table.
- All offsets and sizes must fit in 32-bit unsigned integers (`<= 0xFFFFFFFF`).

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File length must be at least `0x0C` bytes.
- `magic` must equal `b"arc2"`.
- `count` must satisfy `0 < count < 0x40000`.
- `index_offset` must satisfy `0x0C <= index_offset < file_size`.
- `count * 0x20` must be `<= file_size - index_offset`.
- For each index record:
  - `name` (before the first NUL byte) must be non-empty.
  - `offset <= file_size` and `size <= file_size - offset`.
  - If `size > 0`, `offset >= 0x0C` and the payload range must not overlap the index table.
- Any violation raises `CorruptArchiveError`.
