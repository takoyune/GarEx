# FFA System Resource Archive (`FFA/DAT`, `FFA/JDAT`, `FFA/ARC`) Specification

## Overview

The FFA System (also known as Black Package) is an archive format family used by visual novels developed with the FFA game engine (such as *X2: Wandering Galaxy* / *X2WIN*). The system utilizes three primary packaging variants:

1. **`FFA/DAT` (Black Package v1)**: A two-file archive pairing a `.dat` payload archive with an external companion `.lst` directory table file.
2. **`FFA/JDAT` (Black Package v2)**: A single self-contained `.dat` file with an index offset pointer at `0x00` and an index table stored at the end of the archive.
3. **`FFA/ARC` (FFA Resource Archive)**: An `.arc` archive identified by magic signatures (`M2TYPE_WAV`, `M2T_BMP`, `M2T_WORD`) with a trailer index structure.

Payload streams inside FFA archives may be stored either as raw uncompressed data or compressed with Okumura 1989 LZSS (identified by an 8-byte header for `.so4` and `.so5` files).

Canonical upstream references:
- Upstream C# implementation (Black Package): [https://github.com/morkt/GARbro/blob/master/ArcFormats/Ffa/ArcBlackPackage.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Ffa/ArcBlackPackage.cs)
- Upstream C# implementation (FFA System Archive): [https://github.com/morkt/GARbro/blob/master/ArcFormats/Ffa/ArcFFA.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Ffa/ArcFFA.cs)
- Upstream C# LZSS implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/LzssStream.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/LzssStream.cs)

---

## 1. `FFA/DAT` Binary Layout (Companion `.lst` Mode)

### Overview
In `FFA/DAT`, the payload data is stored sequentially in a `.dat` file, while the directory index resides in a companion `.lst` file located in the same directory (`filename.lst`).

```
+-------------------------------------------------------------+
| Companion File: filename.lst                                |
| Array of 22-byte (0x16) directory records:                  |
| - File Name (14 bytes CP932 / Shift-JIS, null-terminated)   |
| - Absolute Payload Offset (uint32 little-endian)            |
| - Payload Size in Bytes (uint32 little-endian)              |
+-------------------------------------------------------------+
| Primary File: filename.dat                                  |
| Sequential Raw / LZSS-compressed File Payloads              |
+-------------------------------------------------------------+
```

### Directory Table Record (`0x16` = 22 bytes)
Each record in the `.lst` file has a fixed size of 22 bytes:

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 14 | `char[14]` | File name (CP932 / Shift-JIS, null-padded/null-terminated). |
| `0x0E` | 4 | `uint32` | Absolute offset in `filename.dat` where file data starts. |
| `0x12` | 4 | `uint32` | Size in bytes of the file data inside `filename.dat`. |

The total entry count is derived as:
$$\text{count} = \frac{\text{lst\_file\_size}}{22}$$

Validation constraints:
- $\text{lst\_file\_size} \pmod{22} == 0$
- $0 < \text{count} \le 65535$ (`0xFFFF`)
- For all entries: $\text{offset} + \text{size} \le \text{dat\_file\_size}$

---

## 2. `FFA/JDAT` Binary Layout (Self-Contained Mode)

### Overview
In `FFA/JDAT`, the index table is embedded within the `.dat` file itself at the tail.

```
+-------------------------------------------------------------+
| Header: 4-byte Index Offset (uint32 little-endian)          |
+-------------------------------------------------------------+
| File Payloads (Data starts at offset 0x04)                  |
+-------------------------------------------------------------+
| Directory Table at index_offset (52 bytes * count)          |
| - File Name (32 bytes CP932 / Shift-JIS, null-padded)       |
| - Relative Payload Offset (uint32 little-endian)            |
| - Payload Size in Bytes (uint32 little-endian)              |
| - Reserved / Unused Padding (12 bytes)                      |
+-------------------------------------------------------------+
```

### Directory Table Record (`0x34` = 52 bytes)
The index table begins at the 4-byte `index_offset` read from offset `0x00`:

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 32 | `char[32]` | File name (CP932 / Shift-JIS, null-padded). |
| `0x20` | 4 | `uint32` | Relative payload offset (effective absolute offset is $4 + \text{rel\_offset}$). |
| `0x24` | 4 | `uint32` | Size of payload data in bytes. |
| `0x28` | 12 | `byte[12]` | Unused padding / zero fields. |

Validation constraints:
- $\text{index\_offset} < \text{file\_size}$
- $(\text{file\_size} - \text{index\_offset}) \pmod{52} == 0$
- Count $0 < \text{count} \le 1048575$ (`0xFFFFF`)
- For all entries: $\text{offset} + \text{size} \le \text{index\_offset}$

---

## 3. `FFA/ARC` Binary Layout (M2T* Resource Mode)

### Overview
`FFA/ARC` files begin with an ASCII signature and end with a trailer index:

- Signatures: `M2TYPE_WAV`, `M2T_BMP`, `M2T_WORD`
- Trailer at $(\text{file\_size} - 20)$:
  - `index_size`: 4 bytes `uint32` at $(\text{file\_size} - 12)$
  - `entry_count`: 4 bytes `int32` at $(\text{file\_size} - 8)$
  - `index_offset` = $\text{file\_size} - 20 - \text{index\_size}$

### Directory Entry (`0x18` = 24 bytes)
| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 16 | `char[16]` | File name (CP932, null-terminated). |
| `0x10` | 4 | `uint32` | Absolute offset of payload in `.arc`. |
| `0x14` | 4 | `uint32` | Size of payload in bytes. |

---

## 4. LZSS Stream Decompression (`.so4`, `.so5`)

For files ending with extension `.so4` or `.so5` (case-insensitive) whose size exceeds 8 bytes, the payload begins with an 8-byte header:

| Offset | Type | Description |
|---|---|---|
| `0x00` | `int32` | Packed (compressed) size in bytes. |
| `0x04` | `int32` | Unpacked (uncompressed) size in bytes. |

If $\text{packed} + 8 == \text{entry\_size}$ and $\text{packed} > 0$ and $\text{unpacked} > 0$, the payload from offset `0x08` for $\text{packed}$ bytes is compressed with standard Okumura 1989 LZSS:

- **Ring Buffer Size**: $N = 4096$ (`0x1000`), mask = `0x0FFF`.
- **Initial Buffer Position**: $r = 4078$ (`0x0FEE`).
- **Buffer Initialization**: All bytes initialized to $0$.
- **Control Byte Flags**: Read 1 byte control token. Bits are examined from LSB to MSB (`bit = 1; bit < 256; bit <<= 1`):
  - **Bit == 1 (Literal)**: Next byte from stream is literal byte. Written to output and ring buffer at $r = (r + 1) \pmod N$.
  - **Bit == 0 (Back-Reference)**: Next 2 bytes from stream:
    - $\text{lo} = \text{ReadByte()}$
    - $\text{hi} = \text{ReadByte()}$
    - $\text{offset} = ((\text{hi} \ \& \ 0\text{xF0}) \ll 4) \mid \text{lo}$
    - $\text{count} = 3 + (\text{hi} \ \& \ 0\text{x0F})$
    - Copy $\text{count}$ bytes from ring buffer position $\text{offset}$ to output and ring buffer at $r$.
- Process continues until $\text{unpacked}$ bytes are decompressed or input stream is exhausted.

---

## 5. Archive Creation

GarEx supports creating both `FFA/DAT` (+ companion `.lst`) and `FFA/JDAT` (self-contained `.dat`):
- For `FFA/DAT`:
  - Output `.dat` writes file payloads consecutively.
  - Output companion `.lst` writes 22-byte entries (`14-byte null-padded name` + `uint32 offset` + `uint32 size`).
- For `FFA/JDAT`:
  - 4-byte header containing index offset.
  - File payloads written consecutively.
  - 52-byte index table appended at the end.
