# Hexenhaus BIN/ODIO (.bin) Format Specification

## Overview

The `BIN/ODIO` format is a flat audio archive container used by **Hexenhaus**. It stores an unnamed sequence of audio streams (synthesized as `.ogg`) indexed by 6-byte offset records following an 18-byte header marked with the ASCII signature `ODIO` and marker `0xCCAE01FF`. Individual entries prefixed with the `ONCE` header are obfuscated using a 4-bit right byte rotation (nibble swap).

- **Engine**: Hexenhaus
- **Tag**: `BIN/ODIO`
- **Aliases**: `ODIO`, `HEXENHAUS/ODIO`
- **Default Extensions**: `.bin`
- **Read/Write**: Read/Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcODIO.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Hexenhaus/ArcODIO.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------+
| Header (0x12 / 18 bytes):                                   |
|   0x00: magic = "ODIO" (uint32 LE = 0x4F49444F)             |
|   0x04: reserved = 0 (uint32 LE)                            |
|   0x08: unknown = 0 (uint16 LE)                             |
|   0x0A: marker = 0xCCAE01FF (uint32 LE)                     |
|   0x0E: unknown = 0 (uint32 LE)                             |
+-------------------------------------------------------------+
| Index Table (count * 6 bytes, starting at 0x12):            |
|   Record 0: offset_0 (uint32 LE), reserved (uint16 LE)      |
|   Record 1: offset_1 (uint32 LE), reserved (uint16 LE)      |
|   ...                                                       |
|   Record count-1: offset_{n-1} (uint32 LE), reserved (u16)  |
+-------------------------------------------------------------+
| Entry Payloads (starting at first_offset = offset_0):       |
|   Raw audio bytes, or 0x2C-byte "ONCE" header + ROR4 body   |
+-------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"ODIO"` (`0x4F49444F` little-endian). |
| `0x04` | `uint32 LE` | `reserved` | Must equal `0`. |
| `0x08` | `uint16 LE` | `unknown0` | Unused by the reader; written as `0`. |
| `0x0A` | `uint32 LE` | `marker` | Must equal `0xCCAE01FF`. |
| `0x0E` | `uint32 LE` | `unknown1` | Unused by the reader; written as `0`. |

---

## Index Table & Entries

The index table begins at offset `0x12`. The first `uint32 LE` at `0x12` is `first_offset`, which determines both the start of payload data and the number of entries:

```text
count = (first_offset - 0x12) / 6
```

Each index record is 6 bytes:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `uint32 LE` | `offset` | Byte offset of the entry payload from the start of the file. |
| `+0x04` | `uint16 LE` | `reserved` | Unused metadata field; written as `0`. |

### Parsing Rules

1. Entry `i`'s size is derived from the next entry's offset (or `file_size` for the final entry `i == count - 1`):
   ```text
   size[i] = (file_size if i == count - 1 else offset[i + 1]) - offset[i]
   ```
2. Entry names are synthesized from the archive file stem and the 0-based index `i`:
   ```text
   {base_name}#{i:04d}.ogg
   ```
3. All entries have type `"audio"`.
4. Directory entries report the raw on-disk `offset` and `size`.

---

## ONCE Entry Obfuscation

When extracting an entry in `read_entry`:

- If `size >= 0x2C` and the first 4 bytes equal `b"ONCE"`:
  - The first `0x2C` bytes are stripped as a header.
  - Each remaining byte `b` is rotated right by 4 bits (nibble swap):
    ```text
    decoded = ((b >> 4) | ((b << 4) & 0xF0))
    ```
- Otherwise, the raw entry bytes are returned unmodified.

---

## Archive Creation

When creating a `BIN/ODIO` archive:

1. Reject empty file lists or counts `>= 0x40000` with `CorruptArchiveError`.
2. Compute `first_offset = 0x12 + count * 6` and ensure all offsets fit within `uint32` (`<= 0xFFFFFFFF`).
3. Write the 18-byte header with `magic = b"ODIO"`, `reserved = 0`, `marker = 0xCCAE01FF`, and zeroed unknown fields.
4. Write `count` 6-byte index records `(offset, 0)` in order.
5. Write each entry's raw payload bytes sequentially.

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File length must be at least `0x18` bytes (18-byte header + at least one 6-byte index record).
- `magic` must equal `b"ODIO"`.
- `reserved` at `0x04` must equal `0`.
- `marker` at `0x0A` must equal `0xCCAE01FF`.
- `first_offset` at `0x12` must satisfy:
  - `first_offset >= 0x18`
  - `first_offset <= file_size`
  - `(first_offset - 0x12) % 6 == 0`
- `count = (first_offset - 0x12) // 6` must satisfy `0 < count < 0x40000`.
- For every entry `i`:
  - `offset[i] >= first_offset`
  - `next_offset >= offset[i]`
  - `next_offset <= file_size`
- Any violation raises `CorruptArchiveError` during `list_entries`, `read_entry`, or `create`.
