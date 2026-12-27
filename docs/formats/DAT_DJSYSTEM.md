# DJSYSTEM DAT/DJSYSTEM (.dat) Format Specification

## Overview

The `DAT/DJSYSTEM` format is a flat resource archive container used by the **DJSYSTEM engine**. It uses a plain-text `cp932` index header terminated by `LIST-END`, followed by entry payloads that may optionally be wrapped in a `DJCODE NLINE-` XOR-obfuscated envelope.

- **Developer / Engine**: DJSYSTEM
- **Tag**: `DAT/DJSYSTEM`
- **Aliases**: `DJSYSTEM/DAT`
- **Default Extensions**: `.dat`
- **Hierarchical**: No
- **Obfuscation**: Optional per-entry `DJCODE NLINE-ENCODE\n` or `DJCODE NLINE-NO-ENCODE\n` XOR-`0xFF` wrapping
- **Read/Write**: Read/Write (`can_write = True`; writer stores raw payloads)
- **Upstream Reference**: [GARbro ArcDAT.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/DjSystem/ArcDAT.cs)

---

## Layout

```text
+-------------------------------------------------------------------+
| Magic Header (21 bytes):                                          |
|   "FILECMB-DATA-LIST-IN\n"                                        |
+-------------------------------------------------------------------+
| Text Index (cp932, one line per entry):                           |
|   <name>\t<start>[<whitespace>]\t<end>\n                          |
|   ...                                                             |
| Terminator Line:                                                  |
|   "LIST-END\n"  (or EOF)                                          |
+-------------------------------------------------------------------+
| Entry Payloads:                                                   |
|   Raw or DJCODE NLINE- wrapped bytes at [start, end)              |
+-------------------------------------------------------------------+
```

---

## Header & Index

- Offset `0x00` must start with the exact 21-byte ASCII signature `b"FILECMB-DATA-LIST-IN\n"`.
- Subsequent lines are decoded as `cp932` until a line equal to `LIST-END` or EOF is reached. Line endings `\n`, `\r\n`, and `\r` are accepted.
- Each entry line must match:

  ```text
  ^(\S+)\t([0-9]+)\s*\t([0-9]+)
  ```

| Field | Type | Description |
| --- | --- | --- |
| `name` | `cp932` string (non-whitespace) | Entry filename. Entries ending with `.vic` are typed as `audio`. |
| `start` | `uint32` (decimal ASCII) | Byte offset of the entry payload from the start of the archive. |
| `end` | `uint32` (decimal ASCII) | Exclusive end byte offset (`size = end - start`). |

---

## Entry Decoding (`DJCODE NLINE-`)

When reading an entry's raw bytes of span `[start, end)`:

1. If the bytes begin with `b"DJCODE NLINE-ENCODE\n"` (20 bytes):
   - Strip the 20-byte prefix and XOR every remaining byte with `0xFF`.
2. Else if the bytes begin with `b"DJCODE NLINE-NO-ENCODE\n"` (23 bytes):
   - Strip the 23-byte prefix and XOR every remaining byte with `0xFF`, **except** consecutive CRLF (`0x0D 0x0A`) pairs which are copied through unchanged (a bare `0x0D` not followed by `0x0A` is XORed).
3. Otherwise:
   - Return the raw bytes unchanged.

---

## Creation Notes

When creating a `DAT/DJSYSTEM` archive:

- Entry count must be in `[1, 0x3FFFF]`.
- Entry names must be non-empty, contain no NUL bytes or whitespace, and be encodable in `cp932`.
- Index offsets are computed via bounded fixed-point iteration until the serialized header/index/terminator byte length stabilizes.
- Payloads are written raw immediately after `LIST-END\n`.
- All offsets and sizes must fit in 32-bit unsigned integers (`<= 0xFFFFFFFF`).

---

## Bounds & Validation

To safely reject corrupt or malformed archives, the decoder enforces:

- File length must be at least 21 bytes and begin with `b"FILECMB-DATA-LIST-IN\n"`.
- Index lines are read in bounded chunks (max 4,096 bytes per line, max 16 MiB total index size) and must be valid `cp932` matching the index entry regex.
- Archive must contain at least 1 entry and fewer than `0x40000` (262,144) entries.
- For each entry:
  - `start <= UINT32_MAX` and `end <= UINT32_MAX`.
  - `end >= start` (no uint32 underflow).
  - `start <= file_size` and `(end - start) <= file_size - start`.
  - If `size > 0`, `start >= index_end` (must not overlap the header or text index).
- Any violation raises `CorruptArchiveError`.
