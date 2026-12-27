# BGI / Ethornell Buriko ARC (.arc) Format Specification

## Overview

The `BURIKO ARC` format is the resource archive format for visual novels powered by the **BGI / Ethornell** engine (Buriko General Interpreter), developed by Ethornell. It is famous for powering titles from studios such as **August** (*Fortune Arterial*, *Daitoshokan no Hitsujikai*, *Yoake Mae yori Ruri Iro na*, *Eustia*) and **Lump of Sugar** (*Tayutama: Kiss on my Deity*, *Nursery Rhyme*, *Hello, Goodbye*). It packages game scripts (`._bp`, `.mjo`), audio (`.wav`), graphics, and system data into `.arc` containers.

- **Engine**: BGI / Ethornell (August / Lump of Sugar)
- **Tag**: `BURIKO ARC` (Aliases: `BURIKO`, `BURIKO_ARC`, `BGI`)
- **Default Extensions**: `.arc`
- **Upstream Reference**: [GARbro ArcBGI.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Ethornell/ArcBGI.cs)

---

## File Structure & Revisions

Two primary archive revisions exist:
1. **BURIKO ARC v2 (`BURIKO ARC20`)**: Used in modern BGI/Ethornell releases. Uses 128-byte (`0x80`) directory records and 96-byte filenames.
2. **BURIKO ARC v1 / BGI (`PackFile    `)**: Used in earlier BGI engines. Uses 32-byte (`0x20`) directory records and 16-byte filenames.

```
+-------------------------------------------------------------+
| Header (16 bytes):                                          |
|   Magic: "BURIKO ARC20" (12 bytes) or "PackFile    " (12 B) |
|   count: int32 (4 bytes LE)                                 |
+-------------------------------------------------------------+
| Directory Index (starts at 0x10):                           |
|   v2 (0x80 bytes per entry):                                |
|     name: 96 bytes (CP932, null-terminated)                 |
|     offset: 4 bytes (uint32 LE, relative to base_offset)    |
|     size: 4 bytes (uint32 LE)                               |
|     reserved: 24 bytes                                      |
|                                                             |
|   v1 (0x20 bytes per entry):                                |
|     name: 16 bytes (CP932, null-terminated)                 |
|     offset: 4 bytes (uint32 LE, relative to base_offset)    |
|     size: 4 bytes (uint32 LE)                               |
|     reserved: 8 bytes                                       |
+-------------------------------------------------------------+
| Base Offset = 0x10 + count * entry_size                     |
+-------------------------------------------------------------+
| Data Payloads:                                              |
|   Payload 0 (at base_offset + entry_0.offset)               |
|   Payload 1 (at base_offset + entry_1.offset)               |
|   ...                                                       |
+-------------------------------------------------------------+
```

---

## Header Specification

| Offset | Type | Field | Description |
|---|---|---|---|
| `0x00` | `char[12]` | `magic` | Fixed ASCII magic string `BURIKO ARC20` (v2) or `PackFile    ` (v1). |
| `0x0C` | `int32` | `count` | Total number of entries contained in the directory index. |

---

## Directory Index

The index table starts immediately at offset `0x10` (16 decimal).

### Version 2 (`BURIKO ARC20`)
- **Record Size**: 128 bytes (`0x80`).
- **Base Offset**:
  $$\text{base\_offset} = 0\text{x}10 + \text{count} \times 0\text{x}80$$
- **Fields**:
  - `0x00..0x5F` (`char[96]`): CP932 / Shift-JIS encoded file name (null-terminated).
  - `0x60..0x63` (`uint32`): File offset relative to `base_offset`:
    $$\text{real\_offset} = \text{base\_offset} + \text{read\_u32}(0\text{x}60)$$
  - `0x64..0x67` (`uint32`): Stored payload size in bytes.
  - `0x68..0x7F` (`byte[24]`): Reserved / padding.

### Version 1 (`PackFile    `)
- **Record Size**: 32 bytes (`0x20`).
- **Base Offset**:
  $$\text{base\_offset} = 0\text{x}10 + \text{count} \times 0\text{x}20$$
- **Fields**:
  - `0x00..0x0F` (`char[16]`): CP932 / Shift-JIS encoded file name.
  - `0x10..0x13` (`uint32`): File offset relative to `base_offset`.
  - `0x14..0x17` (`uint32`): Stored payload size in bytes.
  - `0x18..0x1F` (`byte[8]`): Reserved / padding.

---

## Payload Formats & Decompression

Payloads stored in a Buriko archive fall into one of three formats:
1. **DSC Compressed Streams (`DSC FORMAT 1.00\0`)**:
   - Signature: `b"DSC FORMAT 1.00\0"` (16 bytes).
   - Decompressed using BGI's custom MSB-first Huffman + LZ sliding window algorithm.
   - Header fields at `offset + 0x10`: `uint32 key`, `int32 output_size`, `uint32 dec_count`.
   - Tree leaf node depths stored at `0x20` (512 bytes) obfuscated with iterative LCG key updates.
2. **BSE Obfuscated Streams (`BSE 1.`)**:
   - Signature: starts with ASCII `b"BSE 1."` (size $\ge 0\text{x}50$).
   - Header (64 bytes at `+0x10`) descrambled using pseudo-random permutation generator `BseGenerator100` or `BseGenerator101`.
   - Followed by uncompressed payload body.
3. **Raw Uncompressed Payloads**:
   - Any file not matching the above signatures is read directly from `real_offset` for `entry.size` bytes.

---

## Archive Creation Specification

When creating a `BURIKO ARC` archive:
1. Construct a Version 2 (`BURIKO ARC20`) archive container:
2. Format header:
   - `0x00..0x0B`: `b"BURIKO ARC20"` (12 bytes).
   - `0x0C..0x0F`: `count` (4 bytes, uint32 LE).
3. Compute `base_offset = 0x10 + count * 0x80`.
4. For each input file:
   - Encode name in `CP932` null-terminated (up to 96 bytes).
   - Calculate relative payload offset `curr_rel = curr_offset - base_offset`.
   - Write 128-byte record: `name[96] + offset[4] + size[4] + reserved[24]`.
5. Sequentially stream file payload bytes starting at `base_offset`.

This produces a standard Buriko ARC20 archive compatible with both native tools and upstream GARbro.

