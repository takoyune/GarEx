# MangaGamer Archive (`PAC/SHA`) Specification

## Overview

The `PAC/SHA` archive format is a flat, uncompressed resource container (`.pac`) used by MangaGamer (`MG`) titles. It stores UTF-8 encoded entry filenames in fixed-size 80-byte directory records followed by raw file payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/MangaGamer/ArcSHA.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/MangaGamer/ArcSHA.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (12 bytes at 0x00):                                  |
| - Magic Signature (4 bytes ASCII: "SHA_")                   |
| - Reserved (4 bytes)                                        |
| - Entry Count (int32 LE)                                    |
+-------------------------------------------------------------+
| Directory Table at 0x0C (0x50 = 80 bytes * count)           |
| - Name Length (uint8, 1..0x3F)                              |
| - Entry Name (UTF-8, padded to offset 0x40)                 |
| - Payload Offset (uint32 LE at +0x40)                       |
| - Payload Size (uint32 LE at +0x44)                         |
| - Reserved (8 bytes at +0x48..+0x50)                        |
+-------------------------------------------------------------+
| Raw File Payloads                                           |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"SHA_"` (`0x5F414853`). |
| `0x04` | 4 | `uint32` | Reserved / unknown (written as `0`). |
| `0x08` | 4 | `int32` | Number of entries (`count`). |

Validation rules:
- `0 < count <= 500_000`
- `0x0C + count * 0x50 <= file_size`
- For every entry:
  - `1 <= name_length <= 0x3F`
  - `offset <= file_size` and `size <= file_size - offset`

---

## Directory Entry (`0x50` = 80 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 1 | `uint8` | Byte length of the UTF-8 filename (`1..63`). |
| `0x01` | 63 | `byte[63]` | UTF-8 encoded filename bytes (only first `name_length` bytes read). |
| `0x40` | 4 | `uint32` | Absolute offset of file payload in archive. |
| `0x44` | 4 | `uint32` | Size of file payload in bytes. |
| `0x48` | 8 | `byte[8]` | Reserved / padding (written as zeroes). |

---

## Archive Creation

Creates a valid `PAC/SHA` archive:
1. Validates `1 <= count <= 500_000` and each UTF-8 entry name is `1..63` bytes.
2. Reserves `0x0C + count * 0x50` bytes at the start of the output stream.
3. Appends raw file payloads sequentially, recording each entry's offset and size.
4. Seeks back to `0x00` and writes `"SHA_"`, `0`, `count`, and the packed directory table.
