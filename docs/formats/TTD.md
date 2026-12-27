# Morning Resource Archive (`TTD` / `.FRC`) Specification

## Overview

The `TTD` format is a flat resource archive container used by **Morning** (`.ttd`). It begins with a 20-byte (`0x14`) header bearing the `.FRC` magic signature, followed by an XOR-encrypted fixed-width directory table and entry payloads that may optionally be wrapped in a `DSFF` LZSS-compressed stream.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Morning/ArcTTD.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Morning/ArcTTD.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (0x14 / 20 bytes at 0x00):                           |
| - Magic Signature: ".FRC" (4 bytes)                         |
| - Index XOR Key (uint32 LE, at +0x04)                       |
| - Reserved (uint32 LE, at +0x08, ignored on read / 0 write) |
| - Entry Count (int32 LE, at +0x0C)                          |
| - Reserved (uint32 LE, at +0x10, ignored on read / 0 write) |
+-------------------------------------------------------------+
| Index Table (0x2C * count bytes at 0x14):                   |
|   XOR-encrypted in 32-bit LE words using Index XOR Key      |
+-------------------------------------------------------------+
| Entry Payloads (at offsets specified by index entries)      |
|   Raw bytes, or "DSFF" + 4-byte header + LZSS stream        |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature: `.FRC` (`0x4352462E` LE). |
| `0x04` | 4 | `uint32` | 32-bit XOR key applied to every 4-byte LE word of the index table. |
| `0x08` | 4 | `uint32` | Reserved / unused header field (zero-filled on write). |
| `0x0C` | 4 | `int32` | Number of archive entries (`count`). Must satisfy `0 < count < 0x40000`. |
| `0x10` | 4 | `uint32` | Reserved / unused header field (zero-filled on write). |

---

## Index Decryption

The index table starts at offset `0x14` and has exact length `count * 0x2C` bytes (always a multiple of 4). Every little-endian `uint32` word in the index buffer is XORed with the header `key` from offset `0x04`:

```
for off in range(0, len(index), 4):
    word_u32_le ^= key
```

---

## Index Entry Layout (`0x2C` / 44 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Stored payload size in bytes (`size`). |
| `0x04` | 4 | `uint32` | Absolute byte offset of entry payload in archive (`offset`). |
| `0x08` | 4 | `uint32` | Reserved / unused field (zero-filled on write). |
| `0x0C` | 32 | `char[32]` | NUL-terminated CP932/ASCII filename (`0x20` bytes). Must be non-empty and non-whitespace. |

---

## Entry Extraction & `DSFF` Compression

- If `entry.size <= 8` or the first 4 bytes at `entry.offset` are not `b"DSFF"`, the stored bytes are returned directly as raw data.
- If `entry.size > 8` and the first 4 bytes at `entry.offset` equal `b"DSFF"`:
  - The 8-byte `DSFF` prefix (`b"DSFF"` followed by a 4-byte header word) is skipped.
  - The remaining `entry.size - 8` bytes are decompressed with **Okumura 1989 LZSS** until EOF using:
    - Sliding window ring buffer size: `0x1000` (4096 bytes)
    - Initial write position: `0xFF0`
    - Initial ring buffer fill byte: `0x00`

---

## Validation Rules

1. `file_size >= 0x14`.
2. Signature at `0x00..0x04` must equal `b".FRC"`.
3. `0 < count < 0x40000`.
4. `count * 0x2C <= file_size - 0x14`.
5. Every entry filename (CP932 C-string in the `0x20`-byte field) must be non-empty and non-whitespace.
6. Every entry payload must satisfy `offset <= file_size` and `size <= file_size - offset`, and non-empty payloads must satisfy `offset >= 0x14`.

---

## Writing (`TTD`)

Creation writes uncompressed `TTD` (`.FRC`) archives:
- Requires `0 < count < 0x40000`.
- Header key and reserved fields are written as `0` (unencrypted index table).
- Each entry filename is derived from the basename of the input path, encoded in CP932, and must have encoded length in `1..0x20` bytes.
- The index table is written at `0x14`, followed immediately by contiguous raw payloads starting at `0x14 + count * 0x2C`.
