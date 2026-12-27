# FrontWing FLT Format Specification

## Overview

The `FLT` format is a hierarchical resource archive used by **FrontWing** games (`.flt` files). It consists of a 256-byte header, a fixed-stride directory table of 256-byte entries (optionally substitution-encrypted), and entry payloads that may be individually zlib-compressed and/or XOR-obfuscated using a key derived from the entry's byte offset.

- **Developer / Engine**: FrontWing
- **Tag**: `FLT`
- **Aliases**: `FRONTWING/FLT`
- **Default Extension**: `.flt`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcFLT.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/FrontWing/ArcFLT.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (256 bytes / 0x100):                                       |
|   0x00: magic = "LIB_PACKDATA0000" (16 bytes ASCII)               |
|   0x10: reserved (uint32 LE)                                      |
|   0x14: count (int32 LE, 0 < count < 0x40000)                     |
|   0x18: reserved (uint32 LE)                                      |
|   0x1C: is_encrypted (int32 LE; 1 = encrypted index, 0 = plain)   |
|   0x20: reserved / padding (224 bytes)                            |
+-------------------------------------------------------------------+
| Directory Index Table (starting at 0x100, count * 0x100 bytes):   |
|   Optional substitution cipher via DefaultNameKey[byte]           |
|   Repeated count times:                                           |
|     +0x00: name (0xE8 / 232 bytes, null-terminated UTF-16LE)      |
|     +0xE8: reserved (2 bytes)                                     |
|     +0xEA: compression (uint8; 1 = zlib, 0 = uncompressed)        |
|     +0xEB: is_encrypted (uint8; 1 = XOR-obfuscated, 0 = plain)    |
|     +0xEC: reserved (4 bytes)                                     |
|     +0xF0: size (uint32 LE, stored/packed payload size)           |
|     +0xF4: unpacked_size (uint32 LE, uncompressed payload size)   |
|     +0xF8: offset (int64 LE, absolute offset from archive start)  |
+-------------------------------------------------------------------+
| Entry Payloads:                                                   |
|   Stored raw or zlib-compressed, optionally XORed with offset key |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[16]` | `magic` | Must equal `b"LIB_PACKDATA0000"`. |
| `0x10` | `uint32 LE` | `reserved0` | Reserved field (written as `0`). |
| `0x14` | `int32 LE` | `count` | Number of directory entries. Must satisfy `0 < count < 0x40000`. |
| `0x18` | `uint32 LE` | `reserved1` | Reserved field (written as `0`). |
| `0x1C` | `int32 LE` | `is_encrypted` | If `1`, the directory index table is decrypted via the 256-byte `DefaultNameKey` substitution table. |
| `0x20` | `uint8[224]` | `padding` | Reserved header padding (written as zeroes). |

---

## Directory Entry Record

Each directory entry is fixed at `0x100` (`256`) bytes:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `uint8[0xE8]` | `name` | Null-terminated UTF-16LE filename (up to 232 bytes; scanned in 2-byte steps for `0x0000`). Must be non-empty. |
| `0xE8` | `uint8[2]` | `reserved0` | Reserved bytes (written as `0`). |
| `0xEA` | `uint8` | `compression` | `1` indicates zlib compression; other values are treated as uncompressed. |
| `0xEB` | `uint8` | `is_encrypted` | `1` indicates byte-wise XOR payload obfuscation; other values are plain. |
| `0xEC` | `uint8[4]` | `reserved1` | Reserved bytes (written as `0`). |
| `0xF0` | `uint32 LE` | `size` | Stored payload size in bytes. |
| `0xF4` | `uint32 LE` | `unpacked_size` | Uncompressed payload size in bytes. |
| `0xF8` | `int64 LE` | `offset` | Absolute byte offset of the entry payload from the start of the archive. |

---

## Encryption & Compression

### Index Table Substitution Cipher

When header offset `0x1C` equals `1`, every byte `b` of the `count * 0x100`-byte index table is transformed via the 256-byte bijective lookup table `DefaultNameKey`:

```text
plaintext_byte = DefaultNameKey[ciphertext_byte]
```

### Entry Payload XOR Key

When an entry's `is_encrypted` byte equals `1`, every byte of its stored payload (before zlib decompression) is XORed with an 8-bit key derived by folding all 8 bytes of the entry's 64-bit `offset`:

```text
key = (offset ^ (offset >> 8) ^ (offset >> 16) ^ (offset >> 24)
       ^ (offset >> 32) ^ (offset >> 40) ^ (offset >> 48) ^ (offset >> 56)) & 0xFF
```

### Entry Payload Compression

When an entry's `compression` byte equals `1`, the (decrypted) payload is decompressed as a standard **zlib** stream. Decoding enforces upper output bounds to prevent decompression bombs.

---

## Creation (Write Support)

The native creator writes standard unencrypted `FLT` archives:

1. Validates entry count (`1 <= count < 0x40000`).
2. Normalizes each path (`\` → `/`, strips leading `/`), rejects empty/blank names or NUL characters, encodes as UTF-16LE, and ensures the encoded name fits within `0xE6` bytes (preserving a 2-byte NUL terminator inside the `0xE8`-byte field).
3. Enforces `uint32` size limits on entry payloads.
4. Writes the 256-byte header (`LIB_PACKDATA0000`, `count`, `is_encrypted = 0`), fixed 256-byte directory records (`compression = 0`, `is_encrypted = 0`, `size = unpacked_size = len(payload)`), and raw payloads.

---

## Bounds & Validation

- File size must be at least `0x100` bytes for header parsing and `0x100 + count * 0x100` for the full index.
- `magic` must equal `b"LIB_PACKDATA0000"`.
- `count` must satisfy `0 < count < 0x40000`.
- Every entry name must have non-zero length before the UTF-16LE NUL terminator and decode cleanly as UTF-16LE.
- For every entry: `offset >= 0`, `size >= 0`, `offset <= file_size`, `size <= file_size - offset`, and for non-empty entries `offset >= index_end` (cannot overlap header/index table).
- Any violation or corrupt zlib stream raises `CorruptArchiveError`.
