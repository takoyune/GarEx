# Leaf Resource Archive (`LAC`) Specification

## Overview

The `LAC` format (`.lac`) is a resource container archive used by Leaf visual novels. Entries are stored in a flat fixed-size directory table immediately following an 8-byte header, and payloads are either raw or compressed with Okumura 1989 LZSS using a space-filled (`0x20`) sliding window.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcLAC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcLAC.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
| - Signature (uint32 LE = 0x0043414C, ASCII "LAC\0")         |
| - Entry Count (int32 LE)                                    |
+-------------------------------------------------------------+
| Directory Table at 0x08 (0x78 = 120 bytes * count)          |
| - Name (0x3E = 62 bytes, CP932/Shift-JIS, null-padded)      |
| - IsPacked flag (uint8, non-zero => LZSS compressed)        |
| - Reserved / padding (13 bytes)                             |
| - Stored Size (uint32 LE)                                   |
| - Unpacked Size (uint32 LE)                                 |
| - Reserved / padding (4 bytes)                              |
| - Offset (int64 LE, absolute offset in archive)             |
| - Reserved / padding (24 bytes)                             |
+-------------------------------------------------------------+
| Entry Payloads (raw or LZSS-compressed)                     |
+-------------------------------------------------------------+
```

### Header (Offset `0x00` - `0x07`)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` LE | Signature: `0x0043414C` (`"LAC\0"`). |
| `0x04` | 4 | `int32` LE | Number of entries (`0 < count < 0x40000`). |

### Directory Entry Record (`0x78` = 120 bytes each)

Starting at offset `0x08`:

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 62 (`0x3E`) | `char[62]` | Entry path/name (CP932 / Shift-JIS, null-terminated/padded). Must be non-empty. |
| `0x3E` | 1 | `uint8` | Compression flag: `0` = uncompressed, non-zero = LZSS compressed. |
| `0x3F` | 13 (`0x0D`) | `byte[13]` | Reserved / skipped. |
| `0x4C` | 4 | `uint32` LE | Stored (packed) payload size in bytes. |
| `0x50` | 4 | `uint32` LE | Uncompressed payload size in bytes. |
| `0x54` | 4 | `byte[4]` | Reserved / skipped. |
| `0x58` | 8 | `int64` LE | Absolute byte offset of payload data in archive. |
| `0x60` | 24 (`0x18`) | `byte[24]` | Reserved / skipped. |

---

## Compression

When the entry's `IsPacked` flag (`offset +0x3E`) is non-zero, the payload is compressed with standard Okumura 1989 LZSS:
- Ring buffer size: `0x1000` (4096 bytes)
- Initial ring buffer write position: `0x0FEE`
- Initial ring buffer fill byte: **`0x20`** (ASCII space)
- Output size is bounded by `Unpacked Size` and `DEFAULT_MAX_DECOMPRESS_SIZE` (256 MiB).

---

## Validation Rules

- Archive length must be at least `8 + count * 0x78`.
- `count` must satisfy `0 < count < 0x40000`.
- Entry names must be non-empty after null truncation.
- For every entry, `0 <= offset <= file_size` and `offset + stored_size <= file_size`.
- In `probe()`, the first entry's `offset` must also be `>= 8 + count * 0x78` to avoid false matches against other formats sharing the `"LAC\0"` signature.
