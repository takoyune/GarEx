# DenSDK DAF1 / DAF2 Format Specification

## Overview

The `DAF1` and `DAF2` formats are hierarchical resource archive containers used by the **DenSDK engine** (`.dat` files). `DAF1` stores a plain directory index table with optional per-entry zlib compression, while `DAF2` obfuscates its header and index integers with a 32-bit XOR key embedded in the header and optionally zlib-compresses the directory index itself.

- **Developer / Engine**: DenSDK
- **Tag**: `DAF1` (also reads `DAF2`)
- **Aliases**: `DENSDK/DAF`, `DAF`
- **Default Extension**: `.dat`
- **Read/Write**: Read (`DAF1` & `DAF2`) / Write (`DAF1`, `can_write = True`)
- **Upstream Reference**: [GARbro ArcDAF.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/DenSDK/ArcDAF.cs)

---

## DAF1 Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (minimum 20 bytes / 0x14):                                 |
|   0x00: magic = "DAF1" (uint32 LE = 0x31464144)                   |
|   0x04: index_offset (uint32 LE)                                  |
|   0x08: count (int32 LE, 0 < count < 0x40000)                     |
|   0x0C: reserved (uint32 LE)                                      |
|   0x10: data_offset (uint32 LE)                                   |
+-------------------------------------------------------------------+
| Directory Index Table (index_offset .. data_offset):              |
|   Repeated count times:                                           |
|     +0x00: entry_size (uint32 LE, > 0x18)                         |
|     +0x04: offset (uint32 LE, absolute file offset)               |
|     +0x08: size (uint32 LE, stored byte length)                   |
|     +0x0C: unpacked_size (uint32 LE)                              |
|     +0x10: reserved (uint32 LE)                                   |
|     +0x14: is_packed (int32 LE; != 0 indicates zlib stream)       |
|     +0x18: name (char[entry_size - 0x18], CP932, null-terminated) |
+-------------------------------------------------------------------+
| Entry Payloads (starting at data_offset):                         |
|   Raw bytes OR standard zlib-compressed stream                    |
+-------------------------------------------------------------------+
```

### DAF1 Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"DAF1"` (`0x31464144` little-endian). |
| `0x04` | `uint32 LE` | `index_offset` | Byte offset of the directory index table. |
| `0x08` | `int32 LE` | `count` | Number of directory entries (`0 < count < 0x40000`). |
| `0x0C` | `uint32 LE` | `reserved` | Unused by reader (written as `0` by creator). |
| `0x10` | `uint32 LE` | `data_offset` | End offset of the index table and start of payload data. |

---

## DAF2 Binary Layout

`DAF2` uses a fixed 48-byte (`0x30`) header with a 32-bit XOR key assembled from four scattered header bytes:

```text
key = (header[0x20] << 24)
    | (header[0x25] << 16)
    | (header[0x2A] << 8)
    |  header[0x2F]
```

### DAF2 Header (48 bytes / `0x30`)

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"DAF2"` (`0x32464144` little-endian). |
| `0x04` | `uint32 LE` | `reserved` | Unused by reader. |
| `0x08` | `int32 LE` | `count ^ key` | Entry count XORed with `key` (`0 < count < 0x40000`). |
| `0x0C` | `uint32 LE` | `reserved2` | Unused by reader. |
| `0x10` | `uint32 LE` | `packed_size ^ key` | Stored byte size of the index table at `0x30`. |
| `0x14` | `uint32 LE` | `unpacked_size ^ key` | Decompressed byte size of the index table. |
| `0x18` | `int32 LE` | `is_packed` | `1` if the index table at `0x30` is zlib-compressed; otherwise raw. |
| `0x1C` | `uint32 LE` | `base_offset ^ key` | Base offset for entry payloads (overridden to `0x30 + packed_size` when `is_packed == 1`). |
| `0x20..0x2F` | `byte[16]` | `key_block` | Contains the 4 key bytes at offsets `0x20`, `0x25`, `0x2A`, `0x2F` (MSB → LSB). |

### DAF2 Directory Entry Record

The index buffer starts at `0x30` (decompressed with zlib if `is_packed == 1`). Each record is variable-length:

| Relative Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint32 LE` | `entry_size ^ key` | Record byte length (must be `>= 0x34` and fit inside remaining index buffer). |
| `+0x04` | `uint32 LE` | `rel_offset ^ key` | Offset relative to `base_offset`. |
| `+0x08` | `uint32 LE` | `size ^ key` | Stored payload size in bytes. |
| `+0x0C` | `uint32 LE` | `unpacked_size ^ key` | Unpacked payload size in bytes. |
| `+0x10..0x2F` | `byte[32]` | `reserved` | Unused metadata bytes. |
| `+0x30` | `int32 LE` | `is_packed` | Non-zero if the entry payload is zlib-compressed. |
| `+0x34` | `char[entry_size - 0x34]` | `name` | Null-terminated CP932 filename (backslashes normalized to `/`). |

---

## Creation (Write Support)

The native creator outputs standard `DAF1` archives containing raw uncompressed entries (`is_packed = 0`):

1. Validates entry count (`1 <= count < 0x40000`).
2. Normalizes each path (`\` → `/`, strips leading `/`), rejects empty names or NUL bytes, encodes names in CP932, and enforces the 1024-byte name limit.
3. Enforces `uint32` bounds on `data_offset`, entry offsets, and entry sizes.
4. Writes the 20-byte `DAF1` header (`index_offset = 0x14`), sequential null-terminated directory records, and raw payload bytes starting at `data_offset`.

---

## Bounds & Validation

- Header must be complete (`>= 0x14` bytes for `DAF1`, `>= 0x30` bytes for `DAF2`).
- `count` must satisfy `0 < count < 0x40000`.
- `DAF1`: `0x14 <= index_offset < data_offset <= file_size`, each `entry_size > 0x18` and within `data_offset`.
- `DAF2`: compressed index `packed_size <= file_size - 0x30`, `unpacked_size <= DEFAULT_MAX_DECOMPRESS_SIZE`, decompressed length must match `unpacked_size`, each `entry_size >= 0x34` and within the index buffer.
- Every entry must have a non-empty CP932 filename, `offset <= file_size`, `size <= file_size - offset`, and for non-empty entries `offset >= data_start` (cannot overlap header/index).
- All zlib decompression uses `safe_zlib_decompress()` with strict upper size bounds.
- Any violation raises `CorruptArchiveError`.
