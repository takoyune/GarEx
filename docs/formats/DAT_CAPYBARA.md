# Winters Resource Archive (`DAT/CAPYBARA`) Specification

## Overview

The `DAT/CAPYBARA` archive format (`.dat`) is a flat, uncompressed resource container used by Winters titles (such as *Kiss x 600 Kanrinin-san no Ponytail*). It consists of a 24-byte header starting with the 16-byte ASCII signature `"CAPYBARA DAT 001"`, an 8-byte-per-entry index table, a newline-delimited CP932 filename table terminated optionally by `:END`, and raw file payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Winters/ArcDAT.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Winters/ArcDAT.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (24 bytes = 0x18 at 0x00):                           |
| - Magic Signature (16 bytes ASCII: "CAPYBARA DAT 001")      |
| - Names Table Offset (uint32 LE at 0x10)                    |
| - Names Table Length (uint32 LE at 0x14)                    |
+-------------------------------------------------------------+
| Index Table at 0x18 (0x08 = 8 bytes per line)               |
| - Payload Offset (uint32 LE at +0x00)                       |
| - Payload Size (uint32 LE at +0x04)                         |
+-------------------------------------------------------------+
| Names Table at names_offset (length = names_length)         |
| - Newline-delimited filenames encoded in CP932/Shift_JIS    |
| - Optional sentinel line ":END" stops directory parsing     |
+-------------------------------------------------------------+
| Raw File Payloads                                           |
| (any valid placement within the archive bounds)             |
+-------------------------------------------------------------+
```

---

## Header Fields (`0x18` bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 16 | `char[16]` | Magic signature `"CAPYBARA DAT 001"` (first 4 bytes `"CAPY"`, `0x59504143` LE). |
| `0x10` | 4 | `uint32` | Absolute offset of the CP932 names table (`names_offset`). |
| `0x14` | 4 | `uint32` | Byte length of the CP932 names table (`names_length`). |

Validation rules:
- `file_size >= 0x18`
- First 16 bytes match `b"CAPYBARA DAT 001"`
- `0x18 <= names_offset <= file_size`
- `0 < names_length <= file_size - names_offset`
- At least one non-empty entry exists before `:END` or end of table.

---

## Index Entry (`0x08` = 8 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Absolute payload offset in bytes from start of archive. |
| `0x04` | 4 | `uint32` | Uncompressed payload size in bytes. |

The index starts at `0x18` and advances by `0x08` bytes for each line read from the names table while `index_offset < names_offset`.
- If a line equals `":END"`, parsing stops immediately.
- Empty lines are skipped in the directory listing while still advancing `index_offset` by `0x08`.

For each non-empty entry:
- `index_offset + 0x08 <= names_offset`
- `offset <= file_size` and `size <= file_size - offset`
- For non-empty payloads (`size > 0`), `offset >= 0x18`

---

## Archive Properties

- **Tag**: `DAT/CAPYBARA`
- **Aliases**: None (`()`)
- **Extensions**: `.dat`
- **Hierarchical**: `false` (flat archive)
- **Compression**: None (raw payloads)
- **Encryption**: None
- **Writable**: `false`
