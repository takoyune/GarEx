# Leaf Resource Archive (`PAK/LAC`) Specification

## Overview

The `PAK/LAC` format (`.pak`) is a flat resource container archive used by Leaf visual novels. It shares the `"LAC\0"` header signature with `LAC` archives, but uses a compact 40-byte directory entry record with bitwise-inverted (`^ 0xFF`) filenames and an inline compressed-payload header for LZSS entries.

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
| Directory Table at 0x08 (0x28 = 40 bytes * count)           |
| - Name (0x1F = 31 bytes, CP932 XOR 0xFF, null-terminated)   |
| - IsPacked flag (uint8, non-zero => LZSS compressed)        |
| - Stored Size (uint32 LE)                                   |
| - Offset (uint32 LE, absolute offset in archive)            |
+-------------------------------------------------------------+
| Entry Payloads (raw or [header + LZSS-compressed])          |
+-------------------------------------------------------------+
```

### Header (Offset `0x00` - `0x07`)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` LE | Signature: `0x0043414C` (`"LAC\0"`). |
| `0x04` | 4 | `int32` LE | Number of entries (`0 < count < 0x40000`). |

### Directory Entry Record (`0x28` = 40 bytes each)

Starting at offset `0x08`:

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 31 (`0x1F`) | `byte[31]` | Entry name encoded as CP932/Shift-JIS, XORed with `0xFF` per byte up to the first `0x00` terminator. Must be non-empty. |
| `0x1F` | 1 | `uint8` | Compression flag: `0` = uncompressed, non-zero = LZSS compressed. |
| `0x20` | 4 | `uint32` LE | Stored (packed) payload size in bytes. |
| `0x24` | 4 | `uint32` LE | Absolute byte offset of payload data in archive. |

---

## Compression

When `IsPacked` (`offset +0x1F`) is non-zero and `Stored Size > 4`, the payload begins with an inline header:
1. Read `first_u32` (`uint32` LE) at `entry.offset`.
2. If `first_u32 == stored_size`, the payload has an **8-byte header**: skip the first 4 bytes and read `unpacked_size` (`uint32` LE) from the next 4 bytes.
3. Otherwise, the payload has a **4-byte header**: `unpacked_size = first_u32`.
4. If `unpacked_size == 0`, treat it as `1`.
5. Decompress the remaining bytes with standard Okumura 1989 LZSS:
   - Ring buffer size: `0x1000` (4096 bytes)
   - Initial ring buffer write position: `0x0FEE`
   - Initial ring buffer fill byte: **`0x00`** (default `LzssStream` fill)
   - Output size is bounded by `unpacked_size` and `DEFAULT_MAX_DECOMPRESS_SIZE` (256 MiB).

When `IsPacked` is non-zero and `Stored Size <= 4`, the entry payload is returned verbatim without decompression.

---

## Validation Rules

- Archive length must be at least `8 + count * 0x28`.
- `count` must satisfy `0 < count < 0x40000`.
- Entry names must have at least one non-zero byte before index `0x1F`.
- For every entry, `index_end <= offset <= file_size` and `stored_size <= file_size - offset`.
- For packed entries with `stored_size > 4`, if the 8-byte header prefix is present (`first_u32 == stored_size`), `stored_size` must be at least `8`.
- `unpacked_size` must not exceed `DEFAULT_MAX_DECOMPRESS_SIZE`.
- In `probe()`, the header signature, count, full index table bounds, first entry name, and first entry offset/size bounds are verified so `PAK/LAC` does not collide with `LAC` archives sharing the `"LAC\0"` signature.
