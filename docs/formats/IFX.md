# Technical Format Specification: IFX

- **Format Tag**: `IFX` (Alias: `WINTERS/IFX`)
- **Engine**: Winters
- **Primary Extension**: `.ifx`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/Winters/ArcIFX.cs
- **Signature**: `0x00000065`
- **Implementation**: `src/garex/backends/native/formats/ifx.py`

---

## 1. Overview

`IFX` is a flat (non-hierarchical), uncompressed resource archive format used by Winters games (e.g., *Kiss x 200 To Aru Bunkou no Hanashi*). It consists of a fixed `0x10000`-byte (65,536-byte) header and sparse index table followed immediately by raw entry payloads.

Entry filenames are not stored in the archive. Entries are synthesized from the archive stem and their 0-based index slot number as `<stem>#<slot:05d>`.

---

## 2. Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

### Header (`0x00` – `0x1F`, 32 bytes)

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `uint32` | `signature` | Format signature `0x00000065` |
| `0x04` | `uint8[0x1C]` | `reserved` | Header padding / unused metadata |

### Sparse Index Table (`0x20` – `0xFFFF`, 4,094 slots × 16 bytes)

Each slot sits at `0x20 + slot_index * 0x10` for `slot_index` in `0 .. 4093`:

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `uint16` | `entry_id` | Non-zero if the slot is occupied; `0` indicates an empty slot |
| `0x02` | `uint16` | `reserved0` | Unused / padding (written as `0`) |
| `0x04` | `uint32` | `offset` | Absolute byte offset of entry payload |
| `0x08` | `uint32` | `size` | Raw uncompressed payload length in bytes |
| `0x0C` | `uint32` | `reserved1` | Unused / padding (written as `0`) |

### Payload Data (`0x10000` – EOF)

Raw entry payloads stored at their indexed byte offsets with no archive-level compression or encryption.

---

## 3. Structural Validation & Security Bounds

1. Archive filename must end with `.ifx` (case-insensitive) for probing.
2. Total file size must be strictly greater than `0x10000` (65,536 bytes).
3. `uint32` at offset `0x00` must equal `0x00000065`.
4. Every active slot (`entry_id != 0`) must satisfy `offset <= file_size` and `size <= file_size - offset`.
5. Every non-empty active slot (`size > 0`) must satisfy `offset >= 0x10000` so payloads cannot overlap the index region.
6. The index must contain at least one active entry.
7. When writing a new archive, entry count must be between `1` and `4094`, and all offsets/sizes must fit within `uint32`.
