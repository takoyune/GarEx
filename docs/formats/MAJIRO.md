# Majiro Game Engine (.arc) Format Specification

## Overview

The `MAJIRO` format is the proprietary archive container of the **Majiro** visual novel engine, developed by 5621 and widely used across commercial visual novel studios including Innocent Grey (*Kara no Shoujo*, *Cartagra*, *Flowers* series), Nekoneko Soft (*White ~Sayonara no Kakera~*), and Studio Mebius. It packages bytecode scripts (`.mjo`), audio, images (`.rc8`, `.rct`), and game configurations into `.arc` archive files.

- **Engine**: Majiro Engine (5621 / Innocent Grey / Nekoneko Soft)
- **Tag**: `MAJIRO` (Alias: `MAJIROARC`)
- **Default Extensions**: `.arc`
- **Upstream Reference**: [GARbro ArcMajiro.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Majiro/ArcMajiro.cs)

---

## Architecture & Layout

A `MAJIRO` archive consists of:
1. **Archive Header** (28 bytes: magic signature, file count, names table offset, and data offset).
2. **Directory Lookup Table**: An array of entry records containing filename hashes, file offsets, and sizes (size field layout varies across format versions 1, 2, and 3).
3. **Names Block**: A continuous sequence of null-terminated CP932 / Shift-JIS strings matching the order of entries in the lookup table.
4. **Data Block**: Sequential raw uncompressed file payloads starting at `data_offset`.

```
+-------------------------------------------------------------+
| Header (28 bytes):                                          |
|   Magic: "MajiroArcVx.000\0" (16 bytes, x in '1','2','3')   |
|   count (4 bytes, uint32 LE)                                |
|   names_offset (4 bytes, uint32 LE)                         |
|   data_offset (4 bytes, uint32 LE)                          |
+-------------------------------------------------------------+
| Lookup Table (starts at 0x1C):                              |
|   Version 1 (8B/entry):  crc32 (4B) + offset (4B)           |
|   Version 2 (12B/entry): crc32 (4B) + offset (4B) + size(4B)|
|   Version 3 (16B/entry): hash64(8B) + offset (4B) + size(4B)|
+-------------------------------------------------------------+
| Names Block (at names_offset):                              |
|   name_0\0 name_1\0 ... name_{count-1}\0                    |
+-------------------------------------------------------------+
| Data Block (at data_offset):                                |
|   Raw payload 0                                             |
|   Raw payload 1                                             |
|   ...                                                       |
+-------------------------------------------------------------+
```

---

## Header Specification

| Offset | Type | Field | Description |
|---|---|---|---|
| `0x00` | `char[16]` | `signature` | Fixed 16-byte signature string `MajiroArcV{v}.000\0` where `{v}` is `'1'`, `'2'`, or `'3'`. |
| `0x10` | `uint32` | `count` | Total number of files stored in the archive. |
| `0x14` | `uint32` | `names_offset` | Absolute byte offset to the start of the file names block. |
| `0x18` | `uint32` | `data_offset` | Absolute byte offset to the start of raw file payloads. |

---

## Directory Lookup Table

The lookup table starts immediately at offset `0x1C` (28 decimal). The record size and fields depend on the format version $V \in \{1, 2, 3\}$:

$$\text{entry\_size} = 4 \times (V + 1)$$

### Version 1 (`MajiroArcV1.000\0`)
- **Entry Size**: 8 bytes ($4 \times 2$).
- **Total Entries in Table**: $\text{count} + 1$ (includes a trailing sentinel entry).
- **Fields**:
  - `uint32_t name_hash`: 32-bit CRC-32 hash of the filename in CP932.
  - `uint32_t offset`: Absolute byte offset of payload.
- **Entry Size Calculation**: The payload size is implicitly calculated from the delta between adjacent offsets:
  $$\text{size}_i = \text{offset}_{i+1} - \text{offset}_i$$
- **Sentinel Record**: The $(\text{count} + 1)$-th record contains `name_hash = 0` and `offset = file_size` (or end of data stream).

### Version 2 (`MajiroArcV2.000\0`)
- **Entry Size**: 12 bytes ($4 \times 3$).
- **Total Entries in Table**: $\text{count}$.
- **Fields**:
  - `uint32_t name_hash`: 32-bit CRC-32 hash of the filename.
  - `uint32_t offset`: Absolute byte offset of payload.
  - `uint32_t size`: File payload size in bytes.

### Version 3 (`MajiroArcV3.000\0`)
- **Entry Size**: 16 bytes ($4 \times 4$).
- **Total Entries in Table**: $\text{count}$.
- **Fields**:
  - `uint64_t name_hash`: 64-bit hash of the filename.
  - `uint32_t offset`: Absolute byte offset of payload.
  - `uint32_t size`: File payload size in bytes.

In all versions, the lookup table size is:
$$\text{table\_size} = (\text{count} + [1 \text{ if } V == 1 \text{ else } 0]) \times \text{entry\_size}$$
$$\text{names\_offset} = 0\text{x}1\text{C} + \text{table\_size}$$

---

## Names Block

The names block begins at `names_offset` and extends to `data_offset`. It contains $\text{count}$ null-terminated CP932 strings:
$$\text{names\_size} = \text{data\_offset} - \text{names\_offset}$$

Each $i$-th null-terminated string corresponds to the $i$-th entry in the lookup table.

---

## Data Block & Payload Extraction

Each file's content is stored raw (uncompressed) at `entry.offset` for `entry.size` bytes. Extraction reads the byte range directly without requiring decryption or decompression keys:
$$\text{data} = \text{file\_stream}[\text{entry.offset} : \text{entry.offset} + \text{entry.size}]$$

---

## Archive Creation Specification

When creating a `MAJIRO` archive:
1. For each file name, calculate its 32-bit CRC-32 hash:
   $$\text{hash} = \text{crc32}(\text{name.encode}('cp932')) \pmod{2^{32}}$$
2. Sort all entries in **ascending order** of their `name_hash`.
3. Compute `names_offset = 0x1C + (count + 1) * 8`.
4. Build the continuous null-terminated names block.
5. Compute `data_offset = names_offset + len(names_block)`.
6. Write the 16-byte signature `MajiroArcV1.000\0`, `count`, `names_offset`, and `data_offset`.
7. Write the lookup table with `(hash, offset)` pairs, terminating with `(0, end_offset)`.
8. Write the names block.
9. Stream the raw file payloads in sorted order.

This produces a standard Version 1 container compatible with all Majiro engine versions and upstream GARbro.

