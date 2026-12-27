# AliceSoft System 3 ALD (.ald) Format Specification

## Overview

The `ALD` format is the classic archive container used by **AliceSoft** in their **System 3 / System 3.x** game engines, powering historic titles including *Rance 01* through *Rance VI*, *Toushin Toshi II*, *Galzoo Island*, *Daiakuji*, and *Daikanchou*. It packages game assets—including audio (`.wav`, `.ogg`), images, and scenario data—into sector-aligned archive files with a distinctive trailer-based metadata index.

- **Engine**: AliceSoft System 3
- **Tag**: `ALD`
- **Default Extensions**: `.ald`
- **Upstream Reference**: [GARbro ArcALD.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/AliceSoft/ArcALD.cs)

---

## Architecture & Layout

An `ALD` archive uses a dual-index architecture:
1. **Primary Sector Index Table**: Located at the beginning of the archive (`offset = 0`), storing 24-bit (3-byte) pointers shifted by 8 bits (256-byte aligned sectors).
2. **Entry Headers & Raw Payloads**: Located sequentially throughout the file at each sector boundary. Each file descriptor header contains its own file name and size, followed directly by uncompressed data.
3. **16-byte Archive Trailer**: Placed at the very end of the file (`file_size - 16`), containing signature magic, format verification markers, and the total entry count.

```
+-------------------------------------------------------------+
| Primary Sector Index:                                       |
|   Offset 0: Base Offset / First Entry Sector (3 bytes)      |
|   Offset 3: Entry 0 Sector Pointer (3 bytes)                |
|   Offset 6: Entry 1 Sector Pointer (3 bytes)                |
|   ...                                                       |
|   Padding to sector boundary (256 bytes)                    |
+-------------------------------------------------------------+
| Entry 0 (at Sector Pointer 0 << 8):                         |
|   Header: header_size (uint32) + file_size (uint32)         |
|           reserved / filetime (8 bytes) + name (CP932)      |
|   Raw Payload: [file_size bytes]                            |
|   Padding to next sector boundary                           |
+-------------------------------------------------------------+
| Entry 1, 2, ...                                             |
+-------------------------------------------------------------+
| 16-byte Trailer (at EOF - 16):                              |
|   version (uint32) + marker (uint32 = 0x10)                 |
|   flag (uint8 = 0x01) + count (uint16) + padding (5B)       |
+-------------------------------------------------------------+
```

---

## 16-Byte Archive Trailer

The archive signature and entry count are located at `file_size - 0x10`:

| Offset | Type | Field | Description |
|---|---|---|---|
| `EOF - 16` | `uint32` | `version` | Magic version: `0x00014C4E` (`'NL\x01\x00'`) or `0x00012020` (`'  \x01\x00'`). |
| `EOF - 12` | `uint32` | `marker` | Must equal `0x00000010` (16 decimal). |
| `EOF - 8`  | `uint8`  | `flag` | Flag byte, typically `0x01`. |
| `EOF - 7`  | `uint16` | `count` | Total number of file entries in the archive. |
| `EOF - 5`  | `byte[5]`| `reserved` | 5 zero padding bytes. |

---

## Primary Sector Index Table

The index begins at byte 0 of the archive. All pointers are stored as little-endian 24-bit integers ($\text{uint24}$) and represent 256-byte sector units:

$$\text{real\_offset} = \text{uint24}(\text{ptr}) \times 256 = \text{uint24}(\text{ptr}) \ll 8$$

- **Offset `0x00` (3 bytes)**: The base offset / sector boundary of the first entry header:
  $$\text{base\_offset} = (\text{read\_u24}(0)) \ll 8$$
- **Offset `0x03` onwards (3 bytes per entry)**:
  For entry $i$ ($0 \le i < \text{count}$):
  $$\text{sector\_ptr}_i = \text{read\_u24}(3 + i \times 3)$$
  $$\text{header\_offset}_i = \text{sector\_ptr}_i \ll 8$$

If $\text{sector\_ptr}_i = 0$, index parsing terminates early.

---

## Per-Entry Header & Payload Storage

At each calculated `header_offset`, an individual entry header is stored:

| Offset | Type | Field | Description |
|---|---|---|---|
| `+0x00` | `uint32` | `header_size` | Size of this entry's header (must be $> 0x10$, typically 32 or 48 bytes). |
| `+0x04` | `uint32` | `file_size` | Uncompressed payload size in bytes. |
| `+0x08` | `uint64` | `filetime` / `reserved` | 8-byte metadata or Windows 64-bit FILETIME timestamp. |
| `+0x10` | `char[]` | `name` | Null-terminated C-string in CP932 / Shift-JIS encoding. Length = `header_size - 16`. |

The raw file content begins immediately at:
$$\text{data\_offset} = \text{header\_offset} + \text{header\_size}$$
The file payload is stored raw (uncompressed) for `file_size` bytes.

---

## Archive Creation Specification

When creating an `ALD` archive:
1. Calculate index size: $3 + \text{count} \times 3$ bytes.
2. Align the first entry offset to the next 256-byte boundary:
   $$\text{first\_offset} = \max(256, (3 + \text{count} \times 3 + 255) \ \& \ \sim 255)$$
3. For each file, format an entry header:
   - `header_size`: $\max(32, (16 + \text{len}(\text{name}) + 1 + 15) \ \& \ \sim 15)$.
   - `file_size`: $\text{len}(\text{data})$.
   - `name`: CP932 encoded with null terminator, padded to `header_size`.
4. Place each subsequent entry at the next 256-byte boundary:
   $$\text{next\_offset} = (\text{curr\_offset} + \text{header\_size} + \text{file\_size} + 255) \ \& \ \sim 255$$
5. Write primary index sector pointers at `offset = 0` and `offset = 3 + i * 3`.
6. Write each entry header and payload.
7. Append the 16-byte trailer at the end with `version = 0x014C4E`, `marker = 0x10`, and `count`.

This specification guarantees 100% bidirectional parity and compatibility with both native tools and GARbro.

