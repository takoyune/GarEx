# Software House Parsley Archive (`PAC/PARSLEY`) Specification

## Overview

The `PAC/PARSLEY` archive format is a flat, uncompressed CG resource container (`.pac`) used by Software House Parsley titles. It stores fixed-size 40-byte directory entries with 32-byte null-terminated Shift-JIS filenames followed by raw file payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Software%20House%20Parsley/ArcPAC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Software%20House%20Parsley/ArcPAC.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
| - Magic Signature (4 bytes ASCII: "PAC0")                   |
| - Entry Count (int32 LE)                                    |
+-------------------------------------------------------------+
| Directory Table at 0x08 (0x28 = 40 bytes * count)           |
| - Entry Name (32 bytes, null-terminated Shift-JIS / cp932)  |
| - Payload Offset (uint32 LE at +0x20)                       |
| - Payload Size (uint32 LE at +0x24)                         |
+-------------------------------------------------------------+
| Raw File Payloads                                           |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"PAC0"` (`0x30434150` LE). |
| `0x04` | 4 | `int32` | Number of entries (`count`). |

Validation rules:
- `0 < count <= 500_000`
- `0x08 + count * 0x28 <= file_size`
- For every entry:
  - Filename (up to the first `0x00` byte) must be non-empty.
  - `offset <= file_size` and `size <= file_size - offset`.

---

## Directory Entry (`0x28` = 40 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 32 | `byte[32]` | Null-terminated filename encoded in Shift-JIS (`cp932`). |
| `0x20` | 4 | `uint32` | Absolute offset of file payload in archive. |
| `0x24` | 4 | `uint32` | Size of file payload in bytes. |

---

## Archive Creation

Creates a valid `PAC/PARSLEY` archive:
1. Validates `1 <= count <= 500_000` and each `cp932`-encoded entry name is `1..32` bytes without embedded null bytes.
2. Reserves `0x08 + count * 0x28` bytes at the start of the output stream.
3. Appends raw file payloads sequentially, recording each entry's `uint32` offset and size.
4. Seeks back to `0x00` and writes `"PAC0"`, `count`, and the packed directory table.
