# Technical Format Specification: AliceSoft System 4 AFA

- **Format Tag**: `AFA`
- **Engine**: AliceSoft System 4 (*Rance* series, *Evenicle*, *Galzoo Island*)
- **Primary Extension**: `.afa`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/AliceSoft/ArcAFA.cs
- **Signatures**: `0x48414641` (`AFAH`)
- **Implementation**: `src/garex/backends/native/formats/afa.py`

---

## 1. Overview

AliceSoft System 4 is the core engine powering famous AliceSoft titles including the *Rance* series (*Rance 01*, *Rance 02*, *Sengoku Rance*, *Rance IX*, *Rance X*) and *Evenicle*.

Resource archives carry the `.afa` extension and typically package hundreds to thousands of game assets (QNT graphics, AJP images, DCF data, OGG audio). Assets may optionally be obfuscated with a fixed 16-byte XOR key and prefixed with an `AFF\0` header.

---

## 2. Archive Header Structures

All multi-byte numeric values are encoded in **Little-Endian (LE)**.

### Version 1 & 2 (`AlicArch` Header)

Archives start with a 44-byte (`0x2C`) header block:

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[4]` | `signature` | Magic string: `b"AFAH"` (`0x48414641`) |
| `0x04` | `uint32` | `header_size`| Header size indicator (typically `0x1C` = 28) |
| `0x08` | `char[8]` | `archive_id` | Identification magic: `b"AlicArch"` |
| `0x10` | `int32` | `version` | Archive version (1 or 2) |
| `0x14` | `uint32` | `flags` | Unknown / flags (typically 1) |
| `0x18` | `uint32` | `base_offset`| Base offset for data payloads (e.g. `0x100000` = 1MB alignment) |
| `0x1C` | `char[4]` | `info_sig` | Block magic: `b"INFO"` |
| `0x20` | `uint32` | `packed_size`| Length of zlib-compressed directory index stream |
| `0x24` | `int32` | `unpacked_size` | Length of decompressed directory index stream |
| `0x28` | `int32` | `count` | Total number of entries in archive |
| `0x2C` | `byte[packed_size]` | `index_data` | Compressed index stream |

### Version 3 (`AFAH` v3)

For modern AliceSoft titles:
- Offset `0x00`: `b"AFAH"`
- Offset `0x04`: `uint32 index_size`
- Offset `0x08`: `int32 version == 3`
- Directory data starts at offset 12 and uses a bitstream-encoded string dictionary with pseudo-random permutation.

---

## 3. Directory Index Table (v1/v2)

Decompressing `index_data` using Deflate/zlib produces the sequential entry table:

For each entry in `0..count-1`:
1. `name_length`: `int32`
2. `index_step`: `int32` (step size to skip string buffer, typically rounded to 4 bytes)
3. `name_buf`: `byte[index_step]` (CP932 / Shift-JIS encoded string of length `name_length`)
4. Unknown fields:
   - If `version >= 2`: Two `int32` values (8 bytes)
   - If `version < 2`: Three `int32` values (12 bytes)
5. `relative_offset`: `uint32`
   - Real archive file offset = `base_offset + relative_offset`
6. `size`: `uint32` (stored size of payload in archive)

---

## 4. Entry Data Descrambling (`AFF\0`)

When extracting an entry at `entry.offset`:
1. Inspect the first 4 bytes of payload.
2. If `payload[:4] == b"AFF\0"`:
   - Header is 16 bytes (`0x10`).
   - True payload size = `entry.size - 0x10`.
   - The first 64 bytes (`0x40`) after the header (offset `entry.offset + 0x10`) are XORed with `AffKey[i % 16]`.
   - The rest of the payload (`data_size - 64`) is stored unencrypted.
3. If payload does not start with `AFF\0`:
   - Data is stored raw without encryption.

### `AffKey` (16 bytes):
```python
AffKey = bytes([
    0xC8, 0xBB, 0x8F, 0xB7, 0xED, 0x43, 0x99, 0x4A,
    0xA2, 0x7E, 0x5B, 0xB0, 0x68, 0x18, 0xF8, 0x88
])
```

