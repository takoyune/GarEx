# Winters Resource Archive (`CFP/CAPYBARA`) Specification

## Overview

The `CFP/CAPYBARA` archive format (`.cfp`) is a flat, uncompressed resource container used by Winters titles (such as *Kiss x 700 Kiss Tantei*). It consists of a 32-byte header starting with the 16-byte ASCII signature `"CAPYBARA DAT 002"`, a 12-byte-per-entry index table, a newline-delimited CP932 filename table, and raw file payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Winters/ArcCFP.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Winters/ArcCFP.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (32 bytes = 0x20 at 0x00):                           |
| - Magic Signature (16 bytes ASCII: "CAPYBARA DAT 002")      |
| - Reserved (uint32 LE at 0x10)                              |
| - Names Table Offset (uint32 LE at 0x14)                    |
| - Names Table Length (uint32 LE at 0x18)                    |
| - Reserved (uint32 LE at 0x1C)                              |
+-------------------------------------------------------------+
| Index Table at 0x20 (0x0C = 12 bytes per line)              |
| - Payload Offset (uint32 LE at +0x00)                       |
| - Payload Size (uint32 LE at +0x04)                         |
| - Reserved (uint32 LE at +0x08)                             |
+-------------------------------------------------------------+
| Names Table at names_offset (length = names_length)         |
| - Newline-delimited filenames encoded in CP932/Shift_JIS    |
+-------------------------------------------------------------+
| Raw File Payloads                                           |
| (placed after names_offset + names_length by the writer;    |
|  readers accept any valid placement within the archive)     |
+-------------------------------------------------------------+
```

---

## Header Fields (`0x20` bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 16 | `char[16]` | Magic signature `"CAPYBARA DAT 002"` (first 4 bytes `"CAPY"`, `0x59504143` LE). |
| `0x10` | 4 | `uint32` | Reserved (written as `0`). |
| `0x14` | 4 | `uint32` | Absolute offset of the CP932 names table (`names_offset`). |
| `0x18` | 4 | `uint32` | Byte length of the CP932 names table (`names_length`). |
| `0x1C` | 4 | `uint32` | Reserved (written as `0`). |

Validation rules:
- `file_size >= 0x20`
- First 16 bytes match `b"CAPYBARA DAT 002"`
- `0x20 <= names_offset <= file_size`
- `0 < names_length <= file_size - names_offset`
- At least one non-empty entry exists.

---

## Index Entry (`0x0C` = 12 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Absolute payload offset in bytes from start of archive. |
| `0x04` | 4 | `uint32` | Uncompressed payload size in bytes. |
| `0x08` | 4 | `uint32` | Reserved (written as `0`). |

The index starts at `0x20` and advances by `0x0C` bytes for each line read from the names table while `index_offset < names_offset`. Empty lines are skipped in the directory listing while still advancing `index_offset` by `0x0C`.

For each non-empty entry:
- `index_offset + 0x0C <= names_offset`
- `offset <= file_size` and `size <= file_size - offset`
- For non-empty payloads (`size > 0`), `offset >= 0x20`

---

## Archive Properties

- **Tag**: `CFP/CAPYBARA`
- **Aliases**: `CAPYBARA/CFP`
- **Extensions**: `.cfp`
- **Hierarchical**: `false` (flat archive)
- **Compression**: None (raw payloads)
- **Encryption**: None
- **Writable**: Supported by native backend

---

## Archive Creation

Creates a valid `CFP/CAPYBARA` archive:
1. Validates `1 <= count < 0x40000` and each entry name is non-empty, non-whitespace, contains no `\r` or `\n`, and encodes cleanly in CP932.
2. Encodes the names table as CRLF (`\r\n`) delimited CP932 bytes.
3. Sets `names_offset = 0x20 + count * 0x0C` and `data_offset = names_offset + len(names_bytes)`.
4. Writes the 32-byte header, the 12-byte-per-entry index table, the names table, and the sequential raw payloads (checking `uint32` bounds for all offsets and sizes).
