# Technical Format Specification: YU-RIS YPF

- **Format Tag**: `YPF`
- **Engine**: YU-RIS (Yu-Ris / CLOCKUP / Akabeisoft2)
- **Primary Extension**: `.ypf`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/Yuris/ArcYPF.cs
- **Signature**: `0x00465059` (`YPF\x00`)
- **Implementation**: `src/garex/backends/native/formats/ypf.py`

---

## 1. Overview

YU-RIS is a popular commercial visual novel engine developed in Japan and utilized by major studios such as CLOCKUP, Akabeisoft2, and others (*G-Senjou no Maou*, *Sharin no Kuni*, *Unionism Quartet*).

Resources (scripts, background music, sound effects, CGs, sprites) are packaged in `.ypf` archives with optional XOR name obfuscation, zlib compression for data streams, and Adler32/CRC32 integrity checksums.

---

## 2. Header Structure

All multi-byte numeric values are encoded in **Little-Endian (LE)**.

The archive starts with a 32-byte (`0x20`) header:

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[4]` | `signature` | Magic string: `b"YPF\x00"` (`0x00465059`) |
| `0x04` | `uint32` | `version` | Engine version code (e.g. `0x1F4` = 500, `0x1D1` = 465, `0x122`, `0x0F7`) |
| `0x08` | `uint32` | `count` | Total number of entries in the archive |
| `0x0C` | `uint32` | `dir_size` | Total byte length of the file index / directory table |
| `0x10` | `byte[16]` | `reserved` | Padding / reserved bytes (usually zeroes) |

---

## 3. Directory Table (File Index)

The directory table begins immediately at offset `0x20` (or `base_offset + 0x20` in executable overlays) and has a total size of `dir_size` bytes.

Each entry is encoded sequentially:

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `+0x00` | `uint32` | `name_hash` | CRC-32 checksum of the original unencrypted CP932 entry name |
| `+0x04` | `uint8` | `name_len_enc`| Obfuscated entry name length |
| `+0x05` | `byte[N]` | `name_raw` | Obfuscated entry filename bytes (`N = name_length`) |
| `+0x05+N` | `uint8` | `type_id` | Resource type identifier |
| `+0x06+N` | `uint8` | `is_packed` | Compression flag: `1` = zlib compressed, `0` = stored uncompressed |
| `+0x07+N` | `uint32` | `unpacked_size` | Decompressed entry size in bytes |
| `+0x0B+N` | `uint32` | `packed_size` | Stored entry size in archive in bytes |
| `+0x0F+N` | `uint32` | `offset` | Absolute archive file offset to start of data payload |
| `+0x13+N` | `uint32` | `checksum` | Adler-32 checksum of stored payload data |
| `+0x17+N` | `byte[E]` | `extra_header` | Extra header bytes (`E = 4` if `version >= 0x1D9`, `8` if `version == 0xDE`, else `0`) |

### Obfuscated Name Length & Swap Tables

The stored length byte `name_len_enc` is decrypted via:
`name_length = DecryptLength(swap_table, name_len_enc ^ 0xFF)`

Where `DecryptLength(table, val)` looks up `val` in the engine swap table:
- If `val` is not found, `val` is returned as-is.
- If `val` is at an odd index `i`: returns `table[i - 1]`.
- If `val` is at an even index `i`: returns `table[i + 1]`.

#### Swap Tables:
* `version < 0x100`: `SwapTable04`
* `0x12C <= version < 0x196`: `SwapTable10`
* `default / version >= 0x196`: `SwapTable00`

```python
SWAP_TABLE_00 = bytes([
    0x03, 0x48, 0x06, 0x35,
    0x0C, 0x10, 0x11, 0x19, 0x1C, 0x1E,
    0x09, 0x0B, 0x0D, 0x13, 0x15, 0x1B, 0x20, 0x23, 0x26, 0x29, 0x2C, 0x2F, 0x2E, 0x32,
])
SWAP_TABLE_04 = bytes([
    0x0C, 0x10, 0x11, 0x19, 0x1C, 0x1E,
    0x09, 0x0B, 0x0D, 0x13, 0x15, 0x1B, 0x20, 0x23, 0x26, 0x29, 0x2C, 0x2F, 0x2E, 0x32,
])
SWAP_TABLE_10 = bytes([
    0x09, 0x0B, 0x0D, 0x13, 0x15, 0x1B, 0x20, 0x23, 0x26, 0x29, 0x2C, 0x2F, 0x2E, 0x32,
])
```

### Filename XOR & Key Guessing

Filename bytes are obfuscated with a single byte key: `name[i] = raw_name[i] ^ key`.
When the key is not explicitly provided in game schemes, it is dynamically inferred by assuming standard 3-character file extensions:
`key = raw_name[name_length - 4] ^ ord('.')`

Filenames are decoded using **Shift-JIS / CP932**.

---

## 4. Resource Type Mapping

| `type_id` | Category | Extensions |
| :---: | :---: | :--- |
| `0` | Script | `.ybn` |
| `1` | Image | `.bmp` |
| `2` | Image | `.png` |
| `3` | Image | `.jpg`, `.jpeg` |
| `4` | Image | `.gif` |
| `5` | Audio / Video | `.wav` (or `.avi` in `version == 0xF7`) |
| `6` | Audio | `.ogg` |
| `7` | Image / Audio | `.psd` (or `.ogg` in `version == 0xF7`) |
| `8` | Image | `.ycg` |
| `9` | Image | `.psb` |

---

## 5. Decompression & Data Extraction

1. Seek to `entry.offset`.
2. Read `entry.packed_size` bytes.
3. If `entry.is_packed != 0`:
   Decompress the byte stream using standard Deflate / zlib decompression (`zlib.decompress(data)`).
4. If `entry.is_packed == 0`:
   The data is stored raw (`unpacked_size == packed_size`).
5. (Optional) Verify payload integrity against `entry.checksum` (Adler-32).

---

## 6. Archive Creation & Repacking

When writing a new YPF archive:
1. Encode all relative filenames to CP932 bytes and compute their CRC-32 hash `name_hash`.
2. Sort file entries ascending by `name_hash`.
3. Compress file data with zlib level 9 if packed, or store raw.
4. Calculate Adler-32 checksum of the stored bytes for each file.
5. Compute directory table size `dir_size = sum(0x17 + len(name) + ExtraHeaderSize)`.
6. Write 32-byte header with signature `YPF\x00`, version (default `0x1F4`), count, and `dir_size`.
7. Write directory table with encrypted name lengths `~DecryptLength(table, len)`.
8. Write payload data sequentially at their assigned offsets.

