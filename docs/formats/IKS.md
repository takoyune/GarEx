# X[iks] Resource Archive (IKS / NPSR) Format Specification

## Overview

The `IKS` format is a flat, single-byte XOR-obfuscated resource archive used by **X[iks]**. It begins with a 16-byte header containing the 4-byte ASCII signature `NPSR` and a 32-bit entry count, followed by a contiguous table of fixed 40-byte (`0x28`) directory records and raw XOR-encoded entry payloads.

- **Tag**: `IKS`
- **Description**: `X[iks] resource archive`
- **Default Extensions**: `.iks`
- **Aliases**: `()`
- **Hierarchical**: No (`IsHierarchic = false`)
- **Read/Write**: Read-only (`can_write = False`)
- **Upstream Reference**: [GARbro ArcIKS.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/ArcIKS.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------+
| Header (16 bytes, 0x00..0x0F):                              |
|   0x00: magic = "NPSR" (uint32 LE = 0x5253504E)             |
|   0x04: count (int32 LE, 0 < count <= 0xFFFFF)              |
|   0x08: reserved / header padding (8 bytes)                 |
+-------------------------------------------------------------+
| Index Table (count * 0x28 bytes, starting at 0x10):         |
|   Entry 0 (40 bytes)                                        |
|   Entry 1 (40 bytes)                                        |
|   ...                                                       |
|   Entry count-1 (40 bytes)                                  |
+-------------------------------------------------------------+
| Entry Payloads (starting at 0x10 + count * 0x28):           |
|   Each entry is XOR-encrypted byte-by-byte with key 0x66    |
+-------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"NPSR"` (`0x5253504E` little-endian). |
| `0x04` | `int32 LE` | `count` | Number of archive entries. Must satisfy `0 < count <= 0xFFFFF` (1,048,575). |
| `0x08` | `byte[8]` | `reserved` | Unused by the reader. |

---

## Index Table & Entries

The index table starts at byte offset `0x10` and consists of `count` records of `0x28` (40) bytes each:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint8` | `name_length` | Length of the entry name in bytes, clamped to `min(0x17, name_length)`. |
| `+0x01` | `byte[0x17]` | `name` | Entry filename encoded in `cp932` (Shift-JIS), only first `name_length` bytes read. |
| `+0x18` | `byte[4]` | `reserved` | Unused padding. |
| `+0x1C` | `uint32 LE` | `size` | Entry payload size in bytes. |
| `+0x20` | `uint32 LE` | `offset` | Byte offset of entry payload from start of archive file. |
| `+0x24` | `byte[4]` | `reserved` | Unused trailing bytes. |

---

## Encryption

Each entry payload is obfuscated with a constant single-byte XOR stream cipher:

```text
plaintext[i] = ciphertext[i] ^ key
```

The known key defined in upstream `ArcIKS.cs` is:

| Title | Key |
| --- | --- |
| `Shikkan ~Hazukashimerareta Karada, Oreta Kokoro~` | `0x66` |

---

## Bounds & Validation

The decoder enforces strict bounds checks and raises `CorruptArchiveError` on violation:

- File length must be at least `0x10` bytes (header size).
- `magic` must equal `b"NPSR"`.
- `count` must satisfy `0 < count <= 0xFFFFF`.
- `data_offset = 0x10 + count * 0x28` must be `<= file_size`.
- For every entry:
  - `name_length` is clamped to `0x17` (23 bytes).
  - `offset >= data_offset` (entry payload must not overlap the header or index table).
  - `offset + size <= file_size` (entry payload must fit within the archive file).
- `read_entry` rejects negative sizes and out-of-bounds `(offset, size)` ranges.
