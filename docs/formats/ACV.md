# Mirai ACV Format Specification

## Overview

The `ACV` format is a hierarchical resource archive used by **Mirai** / **non color** engine games (`.dat` files). It extends the base `non color` `DAT` format with a 4-byte `ACV1` signature and a fixed 32-bit master key (`0x8B6A4E5F`) used to obfuscate the entry count and index offsets.

- **Developer / Engine**: Mirai / non color
- **Tag**: `ACV`
- **Aliases**: *(none)*
- **Default Extension**: `.dat`
- **Read/Write**: Read-only (`can_write = False`)
- **Upstream Reference**: [GARbro ArcACV.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/NonColor/ArcACV.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+----------------------------------------------------------------------+
| Header (8 bytes):                                                    |
|   0x00: signature = "ACV1" (uint32 LE: 0x31564341)                   |
|   0x04: count_xor = count ^ 0x8B6A4E5F (int32 LE)                    |
+----------------------------------------------------------------------+
| Directory Index Table (starting at 0x08, count * 21 bytes):          |
|   Repeated count times (0x15 / 21 bytes per entry):                  |
|     +0x00: hash (uint64 LE, CRC-64 of CP932 entry filename)          |
|     +0x08: flags_xor (uint8; flags = flags_xor ^ (hash & 0xFF))      |
|     +0x09: offset_xor (uint32 LE;                                    |
|              offset = offset_xor ^ (hash & 0xFFFFFFFF) ^ 0x8B6A4E5F) |
|     +0x0D: size_xor (uint32 LE;                                      |
|              size = size_xor ^ (hash & 0xFFFFFFFF))                  |
|     +0x11: unpacked_size_xor (uint32 LE;                             |
|              unpacked_size = unpacked_size_xor ^ (hash & 0xFFFFFFFF))|
+----------------------------------------------------------------------+
| Entry Payloads:                                                      |
|   Stored as zlib-compressed streams (optionally XOR-32 encrypted)    |
|   or raw/name-XORed bytes (requires external filename map)           |
+----------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `signature` | Must equal `b"ACV1"` (`0x31564341`). |
| `0x04` | `int32 LE` | `count_xor` | Entry count XORed with `0x8B6A4E5F`. Decoded `count` must satisfy `0 < count < 0x40000`. |

---

## Directory Entry Record

Each directory entry is fixed at `21` (`0x15`) bytes, starting immediately after the 8-byte header at offset `0x08`:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `uint64 LE` | `hash` | CRC-64 hash of the entry's CP932-encoded filename (polynomial `0x42F0E1EBA9EA3693`, init `~0`, xorout `~0`). |
| `0x08` | `uint8` | `flags_xor` | Entry flags XORed with `hash & 0xFF`. Bit `0x02` (`flags & 2`) indicates zlib compression (`IsPacked`). |
| `0x09` | `uint32 LE` | `offset_xor` | Absolute payload offset XORed with `(hash & 0xFFFFFFFF) ^ 0x8B6A4E5F`. |
| `0x0D` | `uint32 LE` | `size_xor` | Stored payload size in bytes XORed with `hash & 0xFFFFFFFF`. |
| `0x11` | `uint32 LE` | `unpacked_size_xor` | Uncompressed payload size in bytes XORed with `hash & 0xFFFFFFFF`. |

Because filenames are not stored inside the archive, entries without an external filename map (`NCFileMap.dat`) are named using the fallback format:

```text
{index:05d}#{hash:08X}
```

---

## Encryption & Compression

### Unpacked Entries (`(flags & 2) == 0`)

In the upstream format, unpacked entries have their decoded `offset`, `size`, and `unpacked_size` additionally XORed with bytes from the original CP932 filename (`name[len >> 1]`, `name[len >> 2]`, `name[len >> 3]`). When `flags != 0`, the payload is also XORed block-by-block with each byte of the filename except the last.

Without an external `non color` filename map (`NCFileMap.dat`) and game scheme, unpacked entries cannot be safely positioned or decrypted. The native decoder raises `EncryptedArchiveError` when encountering them.

### Packed Entries (`(flags & 2) != 0`)

Packed entries do not apply filename-byte masking to `offset`, `size`, or `unpacked_size`:

- When no game scheme master key is used (`master_key = 0`):
  - If `flags == 6`: each 32-bit little-endian word of the stored payload is XORed with `hash & 0xFFFFFFFF` (any trailing 1–3 bytes remain unchanged).
  - Other packed flag values (e.g. `flags == 2`): payload is not XOR-decrypted.
- The resulting payload is decompressed as a standard **zlib** stream with strict output size bounds (`safe_zlib_decompress`).

---

## Bounds & Validation

- File size must be at least `8` bytes for header parsing and `8 + count * 21` bytes for the directory index.
- `signature` must equal `b"ACV1"`.
- Decoded signed 32-bit `count` must satisfy `0 < count < 0x40000`.
- For every packed entry: `offset <= file_size`, `size <= file_size - offset`, and for non-empty entries `offset >= index_end` (cannot overlap header/index table).
- `unpacked_size` is bounded by `DEFAULT_MAX_DECOMPRESS_SIZE` (256 MB) to guard against decompression bombs.
- Any bounds violation or invalid zlib stream raises `CorruptArchiveError`; unpacked entries requiring an external filename map raise `EncryptedArchiveError`.

---

## Read-Only Rationale

`ACV` does not store entry filenames inside the archive (only 64-bit CRC-64 hashes), matching upstream `ArcACV.cs` (`CanWrite = false`). Because lossless archive creation would require generating an accompanying external filename database, `can_write` is `False`.

## Upstream Caveats

- Upstream `string.Format("{0:D5}#{1:X8}", i, entry.Hash)` formats the 64-bit `hash` with a minimum width of 8 hex digits rather than zero-padding to 16 digits.
- Upstream `DecryptData` iterates `data.Length / 4` times using 32-bit pointers, leaving trailing `len(data) % 4` bytes unmodified.
