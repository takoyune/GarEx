# Yuka Script Engine Archive (`YKC`) Specification

## Overview

The `YKC` archive format is the resource packaging container used by visual novels built on the **Yuka Script Engine** (`.ykc`, `.dat`). It stores hierarchical asset paths (scripts `.yks`, graphics, audio, and data files) with either Shift-JIS (`CP932`) or `UTF-8` filename encoding depending on version.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Yuka/ArcYKC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Yuka/ArcYKC.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (24 bytes at 0x00):                                  |
| - Magic Signature (4 bytes ASCII: "YKC0")                   |
| - Version Tag (uint32 LE: 0x3130 = "01" / 0x3230 = "02")    |
| - Header Size / Data Start (uint32 LE, typically 0x18)      |
| - Reserved (4 bytes)                                        |
| - Index Offset (uint32 LE)                                  |
| - Index Length in Bytes (uint32 LE)                         |
+-------------------------------------------------------------+
| File Payloads (starting at 0x18)                            |
+-------------------------------------------------------------+
| Null-Terminated Name String Table                           |
+-------------------------------------------------------------+
| Directory Index Table at index_offset (20 bytes * count)    |
| - Name Offset (uint32 LE)                                   |
| - Name Length in Bytes (uint32 LE)                          |
| - Payload Offset (uint32 LE)                                |
| - Payload Size (uint32 LE)                                  |
| - Reserved / Flags (uint32 LE, typically 0)                 |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"YKC0"` (`0x30434B59`). |
| `0x04` | 4 | `uint32` | Version: `0x3130` (`"01\0\0"`, CP932 names) or `0x3230` (`"02\0\0"`, UTF-8 names). |
| `0x08` | 4 | `uint32` | Data start offset (typically `0x18`). |
| `0x0C` | 4 | `uint32` | Reserved / zero. |
| `0x10` | 4 | `uint32` | Absolute offset of directory index table (`index_offset`). |
| `0x14` | 4 | `uint32` | Total byte length of directory index table (`index_length`). |

Validation rules:
- `index_offset < file_size`
- `index_length > 0` and `index_offset + index_length <= file_size`
- Entry count `count = index_length // 20` with `0 < count <= 500_000`
- For every entry: `offset + size <= file_size` and `name_offset + name_length <= file_size`

---

## Directory Entry (`0x14` = 20 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Absolute offset of entry name in archive. |
| `0x04` | 4 | `uint32` | Byte length of entry name (may include trailing NUL byte). |
| `0x08` | 4 | `uint32` | Absolute offset of file payload. |
| `0x0C` | 4 | `uint32` | Size of file payload in bytes. |
| `0x10` | 4 | `uint32` | Reserved / unused (written as `0`). |

Filename decoding:
- Version `0x3130` (`YKC001`): `cp932` (Shift-JIS), stripping any trailing NUL byte.
- Version `0x3230` (`YKC002`): `utf-8`, stripping any trailing NUL byte.

---

## `.yks` Script Decryption (`YKS001`)

When extracting an entry whose name ends with `.yks` (case-insensitive) and whose size is at least `0x24` bytes:
- Check bytes `0x00..0x06 == b"YKS001"` and `uint16 LE` at `0x06 == 1`.
- Read `text_offset = uint32 LE` at `0x20`.
- If `text_offset < len(data)`:
  - XOR every byte from `text_offset` to end of file with `0xAA`.
  - Clear the encryption flag byte at offset `0x06` (`data[6] = 0`).

---

## Archive Creation

Creates a valid `YKC001` archive:
1. Reserves 24-byte header at offset `0x00`.
2. Writes raw file payloads sequentially starting at `0x18`.
3. Writes NUL-terminated CP932 filename strings.
4. Appends 20-byte directory records pointing to the name table and payload offsets.
5. Seeks back to `0x00` and writes `"YKC001\x00\x00"`, `0x18`, `0`, `index_offset`, and `index_length`.
