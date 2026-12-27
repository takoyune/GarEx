# NEKOPACK4 / NekoSDK (.pak) Format Specification

## Overview

The `NEKOPACK4` format (also tagged as `NEKOPACK/4`) is the primary resource packaging format for visual novels powered by the **NekoSDK** engine (developed by Waffle and affiliated studios, e.g., *Maid to Majutsushi*). It packages game assets such as background art, CGs, music, sound effects, scripts, and interface graphics into `.pak` containers.

- **Engine**: NekoSDK (Waffle)
- **Tag**: `NEKOPACK/4` (Aliases: `NEKOPACK4`, `NEKOPACK`, `WAFFLE`)
- **Default Extensions**: `.pak`
- **Upstream Reference**: [GARbro ArcPAK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/NekoSDK/ArcPAK.cs)

---

## File Structure

A `NEKOPACK4` archive consists of:
1. **Archive Header** (14 bytes for version `'A'`, 10 bytes for version `'S'`)
2. **Directory Index Table** (variable length containing file descriptors)
3. **Payload Data Stream** (consecutively packed zlib-compressed streams with scrambled headers)

```
+-------------------------------------------------------------+
| Header: "NEKOPACK4" (9 bytes) + Version (1 byte: 'A' or 'S')|
+-------------------------------------------------------------+
| Index Size (4 bytes, uint32 LE, Version 'A' only)           |
+-------------------------------------------------------------+
| Index Table:                                                |
|   Entry 0: name_len (uint32) + name (CP932)                 |
|            offset ^ key (uint32) + size ^ key (uint32)      |
|   Entry 1: ...                                              |
+-------------------------------------------------------------+
| Payloads:                                                   |
|   Payload 0: [scrambled header (4B)] [deflate] [unpacked_sz]|
|   Payload 1: ...                                            |
+-------------------------------------------------------------+
```

---

## Header Specification

| Offset | Type | Field | Description |
|---|---|---|---|
| `0x00` | `char[9]` | `magic` | Fixed ASCII string `NEKOPACK4`. |
| `0x09` | `uint8` | `version` | Version byte: ASCII `'A'` (`0x41`) or `'S'` (`0x53`). |
| `0x0A` | `uint32` | `index_size` / `first_name_len` | For `'A'`: Total size in bytes of the index table.<br>For `'S'`: Length of first file name (index starts at `0x0A`). |

### Offset Calculations by Version

- **Version `'A'`**:
  - `index_offset = 0x0E` (14)
  - `index_end = 0x0E + index_size`
- **Version `'S'`**:
  - `index_offset = 0x0A` (10)
  - `index_end = 0x0A + ReadUInt32(0x0A) + 12`

---

## Directory Index Table

The directory index follows sequentially until `index_end` (or until a file entry has `name_length == 0`):

```c
struct NekoEntry {
    uint32_t name_length;       // Length of file name bytes including null terminator
    char     name[name_length]; // CP932 encoded file name (null-terminated)
    uint32_t enc_offset;        // file_offset ^ name_key
    uint32_t enc_size;          // payload_size ^ name_key
};
```

### Name Key Calculation

The file name string is used to compute a 32-bit XOR mask (`name_key`). Each byte of the raw `name` buffer is interpreted as a **signed 8-bit integer** (`int8_t` / C# `sbyte` in the range `[-128, 127]`):

$$\text{name\_key} = \sum_{i=0}^{\text{name\_length}-1} \text{sbyte}(name[i]) \pmod{2^{32}}$$

In Python:
```python
key = 0
for b in name_bytes:
    sb = b if b < 128 else b - 256
    key = (key + sb) & 0xFFFFFFFF
```

The real file offset and compressed payload size are recovered by XORing with `name_key`:
$$\text{offset} = \text{enc\_offset} \oplus \text{name\_key}$$
$$\text{size} = \text{enc\_size} \oplus \text{name\_key}$$

---

## Payload Storage & Decompression

Each payload entry in the archive stores zlib-compressed data with an obfuscated 4-byte header and a 4-byte uncompressed size trailer:

```
[0:4]               4 bytes: Obfuscated zlib header (XOR scrambled)
[4:size-4]          (size - 8) bytes: Raw Deflate / zlib compressed data
[size-4:size]       4 bytes: Uncompressed size (uint32 LE)
```

### Payload Obfuscation Key

The decryption key is derived from the entry's stored `size`:
$$\text{payload\_key} = \left(\lfloor\frac{\text{size}}{8}\rfloor + 0\text{x}22\right) \pmod{2^{32}}$$

The first 4 bytes of the payload (`header`) are unscrambled iteratively:
```python
header = bytearray(raw_payload[:4])
key = (size // 8 + 0x22) & 0xFFFFFFFF
for i in range(len(header)):
    header[i] ^= (key & 0xFF)
    key = (key << 3) & 0xFFFFFFFF
```

### Decompression Stream

The full compressed zlib stream is reconstructed by prefixing the unscrambled 4-byte header to the remaining payload body (excluding the final 4-byte unpacked size):

$$\text{compressed\_stream} = \text{header} + \text{raw\_payload}[4 : \text{size} - 4]$$

Decompress with `zlib.decompress(compressed_stream)`. The resulting byte length must equal `unpacked_size` (`uint32` read from `raw_payload[size - 4 : size]`).

---

## Archive Creation Specification

Native archive creation constructs a standard Version `'A'` container:
1. For each input file, compress content using standard `zlib.compress(data)`.
2. Append `len(data)` as 4 bytes (`<I`) to the compressed stream.
3. Obfuscate the first 4 bytes using the payload key derived from `len(payload)`.
4. Encode file names in `CP932` with a null terminator.
5. Compute `name_key` for each file descriptor.
6. Calculate `index_size` and place payloads at `data_offset = 0x0E + index_size`.
7. Write `b"NEKOPACK4A"`, `index_size`, directory index records with XORed offsets/sizes, followed by the payloads.

This guarantees 100% bidirectional parity and compatibility with both native tools and GARbro.

