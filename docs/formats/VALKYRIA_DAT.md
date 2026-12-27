# Valkyria Resource Archive (`DAT/VALKYRIA`) Specification

## Overview

The `DAT/VALKYRIA` archive format is the resource packaging container used by Valkyria game engines across commercial visual novels (such as Valkyria visual novel releases). Archives typically use the `.dat` file extension and bundle game images (`.mg2`), audio, and script data.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Valkyria/ArcDAT.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Valkyria/ArcDAT.cs)

---

## File Structure

A Valkyria DAT archive consists of a 4-byte header specifying the directory index size, followed by fixed 268-byte directory entries, followed by the contiguous raw file payloads:

```
+-------------------------------------------------------------+
| Header: 4-byte Index Size (uint32 little-endian)            |
+-------------------------------------------------------------+
| Directory Entries (268 bytes * count)                       |
| - File Name (260 bytes CP932 / Shift-JIS, null-padded)      |
| - Relative Payload Offset (uint32 little-endian)            |
| - Payload Size (uint32 little-endian)                       |
+-------------------------------------------------------------+
| Base Offset = 4 + Index Size                                |
+-------------------------------------------------------------+
| Sequential File Payloads (Raw Uncompressed Streams)         |
+-------------------------------------------------------------+
```

---

## Binary Layout & Directory Entries

### 1. Header (Offset 0x00)

| Offset | Type | Description |
|---|---|---|
| `0x00` | `uint32` | Index size in bytes ($\text{index\_size}$). Must be an exact multiple of $268$ (`0x10C`). |

The entry count is derived as:
$$\text{count} = \frac{\text{index\_size}}{268}$$

The base offset where file payloads begin is:
$$\text{base\_offset} = 4 + \text{index\_size}$$

### 2. Directory Entry (268 bytes each, offset 0x04)

Starting at offset `0x04`, each file is described by a 268-byte (`0x10C`) record:

| Offset | Type | Description |
|---|---|---|
| `+0x000` | `char[260]` | File name (CP932 / Shift-JIS, null-padded up to 260 bytes) |
| `+0x104` | `uint32` | Relative byte offset to payload from $\text{base\_offset}$ |
| `+0x108` | `uint32` | Unpacked payload size in bytes |

The absolute file offset in the archive is:
$$\text{absolute\_offset} = \text{base\_offset} + \text{relative\_offset}$$

---

## Payload Data & Compression

Valkyria DAT archives store assets as raw, uncompressed, unencrypted sequential byte streams. Extraction requires no decompression pass, directly slicing `[offset : offset + size]`.

---

## Archive Creation (`CanWrite = True`)

To generate a valid Valkyria DAT package:
1. Compute $\text{index\_size} = \text{count} \times 268$.
2. Write 4-byte $\text{index\_size}$ (`uint32` little-endian).
3. Compute $\text{base\_offset} = 4 + \text{index\_size}$.
4. Track $\text{curr\_relative\_offset} = 0$.
5. For each file:
   - Encode name in CP932, padded to 260 bytes with nulls.
   - Write 4-byte $\text{curr\_relative\_offset}$.
   - Write 4-byte file size.
   - Increment $\text{curr\_relative\_offset} += \text{size}$.
6. Write the raw file data sequentially.

