# Technical Format Specification: CIRCUS PCK

- **Format Tag**: `PCK/CIRCUS` (Aliases: `PCK`)
- **Engine**: CIRCUS (*D.C. ~Da Capo~* series, *Suika*, *Archimedes*)
- **Primary Extension**: `.pck`, `.dat`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/Circus/ArcPCK.cs
- **Signatures**: Signature-less binary table format
- **Implementation**: `src/garex/backends/native/formats/circus_pck.py`

---

## 1. Overview

CIRCUS is a prolific visual novel developer famous for the *D.C. ~Da Capo~* franchise. Their engine packages game assets (such as proprietary `.CRX` graphics, scripts, and sound effects) into `.PCK` resource archives.

Archives feature a dual-table directory architecture:
1. **Primary Offset/Size Table**: Quick lookup table for sequential offsets and payload lengths.
2. **Entry Metadata Table**: Contains 56-byte CP932 / Shift-JIS relative file paths and redundant offset/size fields for verification.

---

## 2. Binary Layout

All multi-byte numeric values are encoded in **Little-Endian (LE)**.

### Archive Header & Table 1

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `int32` | `count` | Total number of entries in the archive |
| `0x04` | `Record[count]` | `lookup_table` | Array of `count` records (8 bytes each): |
| `+0x00` | `uint32` | `offset` | Absolute archive file offset to start of data payload |
| `+0x04` | `uint32` | `size` | Length of data payload in bytes |

Total size of Table 1 = `count * 8` bytes.

---

### Table 2: Entry Metadata Index

Table 2 starts immediately at offset `4 + count * 8`:

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `+0x00` | `char[56]` | `name` | Null-terminated CP932 / Shift-JIS relative file path |
| `+0x38` | `uint32` | `offset` | Absolute archive file offset (must match Table 1 `offset`) |
| `+0x3C` | `uint32` | `size` | Length of data payload (must match Table 1 `size`) |

Total size of Table 2 = `count * 0x40` bytes (`64` bytes per entry).  
Total directory index size = `4 + count * 0x48` bytes.

---

## 3. Structural Validation & Probing

To accurately recognize a CIRCUS PCK archive without relying on magic bytes:
1. `count` must be a sane positive integer (`0 < count <= 500,000`).
2. `index_size = 4 + count * 0x48`.
3. The first entry offset in Table 1 (`first_offset = ReadUInt32(4)`) must be `>= index_size` and `< file_size`.
4. The first entry offset in Table 2 (`ReadUInt32(4 + count * 8 + 0x38)`) must equal `first_offset`.
5. Every entry's `offset + size <= file_size`.

---

## 4. Extraction & Repacking

* **Payload Storage**: Assets are stored sequentially as raw byte streams starting at `first_offset` (typically aligned to 16 bytes or `0x800`).
* **Repacking**:
  1. Write `int32(count)`.
  2. Write Table 1 records (`uint32(offset)`, `uint32(size)`).
  3. Write Table 2 records (`name[:56].ljust(56, b'\x00')`, `uint32(offset)`, `uint32(size)`).
  4. Pad to `first_offset`.
  5. Write sequential file payload bytes.

