# CatSystem DAT/CSPACK (.dat) Format Specification

## Overview

The `DAT/CSPACK` format is a flat resource archive container used by the **CatSystem engine**. It identifies itself with the ASCII magic `CsPack2`, stores entry filenames as base-40 packed integers, and obfuscates each entry's end offset by XORing it with the first two filename words.

- **Developer / Engine**: CatSystem
- **Tag**: `DAT/CSPACK`
- **Aliases**: `CSPACK`, `CATSYSTEM/CSPACK`
- **Default Extensions**: `.dat`
- **Hierarchical**: No
- **Compression**: None (raw payloads)
- **Obfuscation**: Base-40 packed filenames; XOR-obfuscated cumulative end offsets
- **Read/Write**: Read/Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcDAT.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/CatSystem/ArcDAT.cs)

---

## Layout

```text
+-------------------------------------------------------------------+
| Header (12 bytes):                                                |
|   0x00  char[7]   Magic: "CsPack2"                                |
|   0x07  uint8     Reserved / padding (written as 0x00)            |
|   0x08  uint32    data_offset (LE)                                |
+-------------------------------------------------------------------+
| Index Table (starting at 0x0C, count * 24 bytes):                 |
|   count = (data_offset - 12) // 24                                |
|   Each entry (24 bytes):                                          |
|     0x00  uint32[5]  Base-40 packed filename (30 digits, LE)      |
|     0x14  uint32     obf_next_offset = word0 ^ word1 ^ next_off   |
+-------------------------------------------------------------------+
| Optional Index Padding (data_offset - (12 + count * 24) bytes)    |
+-------------------------------------------------------------------+
| Entry Payloads (contiguous, starting at data_offset)              |
+-------------------------------------------------------------------+
```

---

## Filename Encoding (Base-40)

The first 20 bytes of each index entry hold 5 little-endian `uint32` words. Each word unpacks to 6 base-40 digits (most-significant digit first), producing a 30-element digit array `digits[0..29]`:

```text
Alphabet = "_0123456789abcdefghijklmnopqrstuvwxyz_"  (length 38)
```

- Digit `0` acts as a terminator when reading character runs.
- Digits `1..10` decode to `'0'..'9'`.
- Digits `11..36` decode to `'a'..'z'`.
- Digit `37` decodes to `'_'`.
- Digits `38` and `39` are invalid and rejected with `CorruptArchiveError`.

Reconstruction order:

1. Read up to `26` characters (`0x1E - 4`) starting at index `0`, stopping at the first `0`.
2. If `digits[0x10] != 0`, append `'.'` and read up to `3` characters starting at index `0x10`, stopping at the first `0`.

---

## Offset Decoding

Entry payloads are contiguous starting at `data_offset`:

```text
next_offset = data_offset
for each entry in index:
    entry.offset = next_offset
    next_offset  = entry_u32[0] ^ entry_u32[4] ^ entry_u32[20]
    entry.size   = next_offset - entry.offset
```

---

## Creation Notes

When creating a `DAT/CSPACK` archive:

- Entry count must be in `[1, 0x3FFFF]`.
- Filenames must contain only characters from `'0'..'9'`, `'a'..'z'`, and `'_'` (plus at most one `'.'` separating stem and extension).
- With an extension, the stem must be `1..15` characters (so a `0` terminator precedes index `0x10`) and the extension must be `1..3` characters.
- Without an extension, the stem must be `1..16` characters (so `digits[0x10]` remains `0`).
- Header byte `0x07` is written as `0x00`, and `data_offset = 12 + count * 24` with no extra index padding.
- All offsets and sizes must fit in unsigned 32-bit integers (`<= 0xFFFFFFFF`).

---

## Bounds & Validation

To safely reject corrupt or malformed archives, the decoder enforces:

- File length must be at least 12 bytes and bytes `0..6` must equal `b"CsPack2"`.
- `data_offset >= 12` and `data_offset <= file_size`.
- `count = (data_offset - 12) // 24` must satisfy `1 <= count < 0x40000`.
- Every base-40 digit visited during name decoding must be `< 38`, and the decoded filename must be non-empty.
- For each entry:
  - `next_offset >= entry.offset` (no uint32 underflow).
  - `entry.offset <= file_size` and `entry.size <= file_size - entry.offset`.
- `read_entry` rejects negative offsets/sizes and any span extending beyond `reader.length`.
- Any violation raises `CorruptArchiveError`.
