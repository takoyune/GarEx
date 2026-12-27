# Technical Format Specification: QLIE PACK/QLIE

- **Format Tag**: `PACK/QLIE`
- **Aliases**: `QLIE`, `QLIE/PACK`
- **Engine**: QLIE
- **Primary Extension**: `.pack`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/Qlie/ArcQLIE.cs
- **Tail Signature**: `FilePackVerX.Y` (ASCII, at `file_size - 0x1C`)
- **Implementation**: `src/garex/backends/native/formats/qlie.py`

---

## 1. Overview

QLIE `.pack` archives store game resources (scripts, images, audio, and nested packages) with a **footer-based** index table. The last `0x1C` (28) bytes identify the archive format version, entry count, and byte offset of the index table.

The native pure-Python decoder supports **unencrypted** `FilePackVer1.x` and `FilePackVer2.x` archives, including `1PC\xff` byte-pair compressed payloads. Archives requiring external game keys (`FilePackVer >= 3.0`, `key.fkey`, or entries with `encryption_method != 0`) raise `EncryptedArchiveError`.

---

## 2. Tail Header Structure (`0x1C` bytes at `EOF - 0x1C`)

All multi-byte integers are **Little-Endian (LE)**.

| Offset | Type | Field | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[11]` | `signature` | ASCII `"FilePackVer"` |
| `0x0B` | `uint8` | `major` | ASCII digit `'0'..'9'` (major pack version) |
| `0x0C` | `uint8` | `dot` | ASCII `'.'` (`0x2E`) |
| `0x0D` | `uint8` | `minor` | ASCII digit `'0'..'9'` (minor pack version) |
| `0x0E` | `byte[2]` | `reserved` | Typically zero padding |
| `0x10` | `int32` | `count` | Number of archive entries (`0 < count <= 500_000`) |
| `0x14` | `int64` | `index_offset` | Absolute offset of the index table (`0 <= index_offset < EOF - 0x1C`) |

---

## 3. Index Table Entries

Each of the `count` sequential entries at `index_offset` has the following layout:

| Offset | Type | Field | Description |
| :--- | :--- | :--- | :--- |
| `+0x00` | `uint16` | `name_length` | Byte length of obfuscated CP932 filename (v1/v2); `<= 0x100` |
| `+0x02` | `byte[N]` | `raw_name` | XOR-obfuscated filename bytes |
| `+0x02+N` | `int64` | `offset` | Entry payload offset within the archive |
| `+0x0A+N` | `uint32` | `size` | Stored (compressed or raw) byte length |
| `+0x0E+N` | `uint32` | `unpacked_size` | Uncompressed payload size in bytes |
| `+0x12+N` | `int32` | `is_packed` | Non-zero if entry payload is compressed (`1PC\xff`) |
| `+0x16+N` | `int32` | `encryption_method` | `0` if unencrypted; non-zero if encrypted |
| `+0x1A+N` | `uint32` | `hash` | Optional entry hash (present in V2 index layout) |

### Filename Obfuscation (V1 / V2)

With `NameKey = 0xC4` and `base = NameKey ^ 0x3E`:
- **V1**: `key = base`
- **V2**: `key = (name_length + base) & 0xFF`
- For `k` in `0 .. name_length - 1`: `raw[k] ^= (((k + 1) ^ key) + k + 1) & 0xFF`
- Decoded as **Shift-JIS / CP932**.

Because `FilePackVer1.0` archives can mix V1/V2 name obfuscation and index hash layouts, the reader tries in order:
1. V1 names, without hash
2. V2 names, without hash
3. V2 names, with hash

---

## 4. `1PC\xff` Compression Format

Compressed entries begin with a 12-byte header:

| Offset | Type | Field | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[4]` | `magic` | `b"1PC\xff"` (`0xFF435031`) |
| `0x04` | `uint8` | `flags` | Bit 0 (`flags & 1`): `1` = 16-bit block count, `0` = 32-bit block count |
| `0x08` | `int32` | `output_length` | Declared decompressed byte size |

Each block encodes a byte-pair substitution dictionary (`node[0, 256]`, `node[1, 256]`) followed by a block symbol count and a stream of symbols expanded via a 256-byte stack. Entries whose `output_length` exceeds `DEFAULT_MAX_DECOMPRESS_SIZE`, whose source stream is truncated, or whose expansion overflows the 256-byte stack raise `CorruptArchiveError`.

---

## 5. Encryption Boundary

- **Unencrypted v1.x / v2.x** entries (`encryption_method == 0`) are extracted natively (with `1PC\xff` decompression when `is_packed != 0`).
- **`FilePackVer >= 3.0`** archives require external key material (`key.fkey`, executable resources, or game-specific key data) and raise `EncryptedArchiveError`.
- **Encrypted entries** (`encryption_method != 0`) inside v1/v2 archives raise `EncryptedArchiveError` on read.
