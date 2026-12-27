# LiLiM / Le.Chocolat Engine Resource Archive (`AOS`, `AOSv2`) Specification

## Overview

The `AOS` and `AOSv2` archive formats are resource containers used by visual novels developed on the LiLiM and Le.Chocolat game engines. Common file extensions are `.aos`, packing scenario scripts (`.scr`), animations/bitmaps (`.abm`, `.cmp`, `.bmp`), sound effects, and voices (`.ogg`).

Two primary versions exist:
1. **`AOS` (Version 1)**: Linked/chained directory blocks interleaved with payloads or indexed with 32-byte directory records.
2. **`AOSv2` (Version 2)**: Centralized directory table located at fixed offset `0x111` (273 decimal), with 40-byte directory records and separate base payload offset.

Payloads with extensions `.scr` or `.cmp` are compressed with dynamic prefix-tree Huffman compression (`HuffmanStream`), with an uncompressed size header.

Canonical upstream references:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Lilim/ArcAOS.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Lilim/ArcAOS.cs)
- Upstream C# Huffman implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/HuffmanCompression.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/HuffmanCompression.cs)

---

## 1. `AOSv2` Binary Layout

```
+-------------------------------------------------------------+
| Header (12 bytes at 0x00):                                  |
| - Signature / Version (int32 = 0)                           |
| - Base Payload Offset (uint32 little-endian)                |
| - Index Size in Bytes (int32 little-endian)                 |
+-------------------------------------------------------------+
| Header Padding (0x0C to 0x111 = 261 bytes zeros)            |
+-------------------------------------------------------------+
| Directory Table at offset 0x111 (40 bytes * count)          |
| - File Name (32 bytes CP932 / Shift-JIS, null-padded)       |
| - Relative Payload Offset (uint32 little-endian)            |
| - Stored (Packed/Raw) Size in Bytes (uint32 little-endian)  |
+-------------------------------------------------------------+
| Base Offset (base_offset >= 0x111 + index_size)             |
+-------------------------------------------------------------+
| Sequential File Payloads (Raw or Huffman Compressed)        |
+-------------------------------------------------------------+
```

### Header (Offset 0x00 - 0x0B)
| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `int32` | Must be `0`. |
| `0x04` | 4 | `uint32` | Absolute offset ($\text{base\_offset}$) where payload data begins. |
| `0x08` | 4 | `int32` | Size of the directory index in bytes ($\text{index\_size}$). |

Validation rules:
- $\text{base\_offset} < \text{file\_size}$
- $0\text{x}111 + \text{index\_size} \le \text{base\_offset}$
- $\text{index\_size} \pmod{40} == 0$
- Count $\text{count} = \text{index\_size} / 40 > 0$

### Directory Entry Record (`0x28` = 40 bytes each)
Starting at fixed offset `0x111` (273 decimal):
| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 32 | `char[32]` | File name (CP932 / Shift-JIS, null-padded). |
| `0x20` | 4 | `uint32` | Relative payload offset ($\text{rel\_offset}$). |
| `0x24` | 4 | `uint32` | Stored size of the entry in bytes. |

The effective absolute offset for each file payload is:
$$\text{abs\_offset} = \text{base\_offset} + \text{rel\_offset}$$

---

## 2. `AOS` Version 1 Binary Layout

In Version 1, directory blocks of 32 bytes (`0x20`) are chained:
- First directory entry begins at offset 0.
- Link sentinel (`IndexLink`): 16 bytes of `0xFF` indicates a forward jump by `0x20 + next_offset` bytes.
- End sentinel (`IndexEnd`): 16 bytes of `0x00` terminates the directory traversal.
- Entry record:
  - `0x00` - `0x0F` (16 bytes): File name (CP932, null-terminated).
  - `0x10` - `0x13` (4 bytes): Relative offset (`uint32`).
  - `0x14` - `0x17` (4 bytes): Stored size (`uint32`).
  - Current offset advances by `0x20`, and payload starts at $\text{current\_offset} + \text{rel\_offset}$.

---

## 3. Dynamic Huffman Decompression

Files with extensions `.scr` or `.cmp` are Huffman-compressed.
- If compressed, the payload begins with a 4-byte little-endian integer specifying the uncompressed size ($\text{unpacked\_size}$).
- The compressed bitstream begins at offset `+4` for $(\text{stored\_size} - 4)$ bytes.

### Prefix Tree Reconstruction
The bitstream is parsed MSB-first:
1. Read 1 bit from the stream:
   - If bit is `1`: An internal node. Allocate node ID $v = \text{token}++$ (starting from $256$). Recursively parse left child ($\text{lhs}[v]$) and right child ($\text{rhs}[v]$). Return $v$.
   - If bit is `0`: A leaf node. Read 8 bits literal symbol from stream. Return symbol ($0 \dots 255$).
2. Tree building terminates when the root node is established.

### Symbol Decoding Loop
Starting at the root symbol:
1. While $\text{symbol} \ge 256$:
   - Read 1 bit from bitstream.
   - If bit is `1`, $\text{symbol} = \text{rhs}[\text{symbol}]$.
   - If bit is `0`, $\text{symbol} = \text{lhs}[\text{symbol}]$.
2. Output literal byte $\text{symbol}$.
3. Repeat until $\text{unpacked\_size}$ bytes are emitted.

### Name Mapping for `.cmp`
Entries ending with `.cmp` represent compressed LiLiM bitmaps. The extension is normalized to `.abm` upon extraction and tagged as image assets.

