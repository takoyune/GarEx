# Nitro+ Resource Archive (`NPP`) Specification

## Overview

The `NPP` format is the resource archive container used by **Nitro+** titles to store scripts, graphics, audio, and other game assets inside hierarchical subdirectories. Entries may be stored raw or compressed using Okumura 1989 LZSS.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/NitroPlus/ArcNPP.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/NitroPlus/ArcNPP.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
| - Magic Signature (4 bytes): 'nitP' (0x5074696E uint32 LE)  |
| - Entry Count (int32 LE)                                    |
+-------------------------------------------------------------+
| Index Table (count * 0x90 bytes at 0x08):                   |
|   Per Entry (0x90 = 144 bytes):                             |
|   - Offset (uint32 LE)                                      |
|   - Packed / Stored Size (uint32 LE)                        |
|   - Unpacked Size (uint32 LE)                               |
|   - IsPacked Flag (int16 LE, non-zero = LZSS)               |
|   - Reserved / Padding (2 bytes)                            |
|   - Subdirectory (0x40 bytes, null-terminated CP932)        |
|   - Filename (0x40 bytes, null-terminated CP932)            |
+-------------------------------------------------------------+
| Entry Payloads (starting at >= 8 + count * 0x90)            |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `b"nitP"` (`0x5074696E` little-endian `uint32`). |
| `0x04` | 4 | `int32` | Number of archive entries (`count`). Must satisfy `0 < count < 0x40000`. |

---

## Index Entry Layout (`0x90` bytes per entry)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Absolute payload offset in the archive. |
| `0x04` | 4 | `uint32` | Stored (compressed or raw) payload size in bytes. |
| `0x08` | 4 | `uint32` | Uncompressed payload size in bytes. |
| `0x0C` | 2 | `int16` | Compression flag (`0` = uncompressed, non-zero = LZSS). |
| `0x0E` | 2 | `bytes` | Reserved / padding (ignored). |
| `0x10` | 64 (`0x40`) | `char[64]` | Null-terminated subdirectory path (CP932 / Shift-JIS). |
| `0x50` | 64 (`0x40`) | `char[64]` | Null-terminated entry filename (CP932 / Shift-JIS). |

---

## Path Resolution

The full entry path combines `subdir` and `name`:

- Both fields are truncated at the first `0x00` byte and decoded as CP932 (Shift-JIS).
- Backslashes (`\`) are normalized to forward slashes (`/`).
- If `subdir` is non-empty, the logical entry name is `{subdir}/{name}`; otherwise `{name}`.

---

## Compression

When the `IsPacked` flag (`int16` at entry offset `0x0C`) is non-zero, the stored slice `[offset : offset + size]` is compressed with standard Okumura 1989 LZSS:

- Ring buffer size: `0x1000` (4096 bytes)
- Initial write position: `0xFEE`
- Initial buffer fill: `0x00`
- Control byte: 8 flags, LSB-first (`1` = literal byte, `0` = 2-byte backreference)
- Backreference: `offset = ((hi & 0xF0) << 4) | lo`, `length = (hi & 0x0F) + 3`

Decompression stops at `unpacked_size` bytes (bounded by `DEFAULT_MAX_DECOMPRESS_SIZE`).

When `IsPacked` is `0`, the entry payload is returned verbatim as `reader[offset : offset + size]`.

---

## Validation Rules

1. `file_size >= 8` and header magic must equal `b"nitP"`.
2. `0 < count < 0x40000`.
3. `data_offset = 8 + count * 0x90` must satisfy `data_offset <= file_size`.
4. For every entry:
   - `name` must be non-empty.
   - `offset >= data_offset`.
   - `offset + size <= file_size`.
   - `unpacked_size <= DEFAULT_MAX_DECOMPRESS_SIZE` (when packed).
