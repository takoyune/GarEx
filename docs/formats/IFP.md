# Technical Format Specification: IFP

- **Format Tag**: `IFP` (Alias: `WINTERS/IFP`)
- **Engine**: Winters
- **Primary Extension**: `.ifp`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/Winters/ArcIFP.cs
- **Signature**: `IAGS_IFP_01     ` (16-byte ASCII, `0x53474149` at offset `0x00`)
- **Implementation**: `src/garex/backends/native/formats/ifp.py`

---

## 1. Overview

`IFP` is a flat (non-hierarchical), uncompressed resource archive format used by Winters titles (e.g., *Kiss x 200 To Aru Bunkou no Hanashi*, *Kiss x 300 Konna Sekai*, *Kiss x 400 Natsukashiki Hibi no Renzoku*). It consists of a 32-byte header, a contiguous array of 16-byte index records, and raw entry payloads (optionally paired with trailing BMP mask payloads).

Entry filenames are not stored in the archive. Entries are synthesized from the archive stem and their 0-based index slot number as `<stem>#<slot:05d>` (with an optional type-specific extension), and paired mask entries are named `<stem>#<slot:05d>M.bmp`.

---

## 2. Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

### Header (`0x00` – `0x1F`, 32 bytes)

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[16]` | `magic` | ASCII magic `IAGS_IFP_01     ` (five trailing spaces) |
| `0x10` | `int32` | `version` | Format version; must equal `1` |
| `0x14` | `uint32` | `reserved0` | Unused / padding (written as `0`) |
| `0x18` | `int32` | `table_field` | Index size encoding: `count = table_field // 0x10 - 1` |
| `0x1C` | `uint32` | `reserved1` | Unused / padding (written as `0`) |

### Index Table (`0x20` – `0x20 + count * 0x10`, `count` slots × 16 bytes)

Each slot sits at `0x20 + slot_index * 0x10` for `slot_index` in `0 .. count - 1`:

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `uint16` | `entry_type` | Resource type ID (`0` indicates an empty/skipped slot) |
| `0x02` | `uint16` | `mask_type` | Optional mask type ID (`0x0B` = BMP mask) |
| `0x04` | `uint32` | `offset` | Absolute byte offset of primary entry payload |
| `0x08` | `uint32` | `size` | Primary payload length in bytes |
| `0x0C` | `uint32` | `mask_size` | Trailing mask payload length in bytes (immediately follows primary payload) |

### Entry Type Mapping

| `entry_type` | Synthesized Extension | Entry `type` |
| :--- | :--- | :--- |
| `0x00` | *(skipped)* | *(skipped)* |
| `0x0B` | `.bmp` | `image` |
| `0x0C` | `.png` | `image` |
| `0x0D` | `.jpg` | `image` |
| `0x15` | *(none)* | `script` |
| other non-zero | *(none)* | `unknown` |

When `mask_type == 0x0B` and `mask_size != 0`, a second entry is emitted with name `<stem>#<slot:05d>M.bmp`, `type = "image"`, `offset = offset + size`, and `size = mask_size`.

### Payload Data (`0x20 + count * 0x10` – EOF)

Raw entry payloads stored at their indexed byte offsets with no archive-level compression or encryption.

---

## 3. Structural Validation & Security Bounds

1. Total file size must be at least `0x20` (32 bytes).
2. Bytes `0x00..0x0F` must exactly match `IAGS_IFP_01     `.
3. `int32` at offset `0x10` must equal `1`.
4. Derived entry count (`table_field // 0x10 - 1`) must satisfy `1 <= count < 0x40000`.
5. `index_end = 0x20 + count * 0x10` must be `<= file_size`.
6. Every active entry (`entry_type != 0`) must satisfy `offset <= file_size`, `size <= file_size - offset`, and (when `size > 0`) `offset >= index_end`.
7. Every active mask entry (`mask_type == 0x0B && mask_size != 0`) must satisfy `mask_offset = offset + size <= file_size`, `mask_size <= file_size - mask_offset`, and `mask_offset >= index_end`.
8. The index must contain at least one active entry.
9. When writing a new archive, entry count must satisfy `1 <= count < 0x40000`, and all offsets/sizes must fit within `uint32`.
