# TopCat Data Archive (`TCD1`) Specification

## Overview

The `TCD1` format is a flat (non-hierarchical), read-only data archive used by **TopCat** game engines (`.tcd`). It stores a 16-byte header, a payload region, an obfuscated offset table of `count + 1` 32-bit unsigned entries, and an obfuscated null-terminated CP932 filename table running through the end of the file.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/TopCat/ArcTCD1.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/TopCat/ArcTCD1.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (0x10 / 16 bytes at 0x00):                           |
| - Magic Signature: "TCD1" (4 bytes, 0x31444354 LE)          |
| - Entry Count (int32 LE, at +0x04)                          |
| - Index Offset (uint32 LE, at +0x08)                        |
| - Names Offset (uint32 LE, at +0x0C)                        |
+-------------------------------------------------------------+
| Entry Payloads                                              |
+-------------------------------------------------------------+
| Offset Table at index_offset ((count + 1) * 4 bytes):       |
| - offsets[0..count-1]: obfuscated uint32 LE start offsets   |
| - offsets[count]: raw uint32 LE sentinel end offset         |
+-------------------------------------------------------------+
| Names Table at names_offset (file_size - names_offset):     |
| - count null-terminated CP932 strings (non-zero bytes +0x57)|
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature: `TCD1` (`0x31444354` LE). |
| `0x04` | 4 | `int32` | Number of entries (`count`). Must satisfy `0 < count < 0x40000`. |
| `0x08` | 4 | `uint32` | Byte offset of the `(count + 1)`-element offset table (`index_offset`). |
| `0x0C` | 4 | `uint32` | Byte offset of the obfuscated filename table (`names_offset`). |

---

## Obfuscation & Entry Resolution

### Offset Table

Each offset `i` for `0 <= i < count` is decoded using 32-bit unsigned arithmetic:

```
offsets[i] = (raw_uint32[i] - ((index_offset << ((i & 7) + 8)) & 0xFFFFFFFF)) & 0xFFFFFFFF
```

The final sentinel offset `offsets[count]` is stored unencrypted as a raw `uint32` LE value.

### Filename Table

Bytes from `names_offset` to `file_size` are decoded in place:

- If `byte != 0`: `decoded = (byte - 0x57) & 0xFF`
- If `byte == 0`: string terminator

Each null-terminated slice is decoded as CP932 (with replacement on invalid sequences). For entry index `entry_num`:

- `offset = offsets[entry_num]`
- `size = offsets[entry_num + 1] - offsets[entry_num]`

---

## Entry Extraction Transforms

`Tcd1Opener` inherits `TcdOpener.OpenEntry`, which applies extension-specific decoding:

- `.OGG`: restores non-reflected CRC-32 checksums (`poly = 0x04C11DB7`, init `0`, xorout `0`) at offset `+0x16` of each `OggS` page header.
- `.TSF`, `.TCT`: reads a 4-byte LE `unpacked_size`, decompresses the LZ stream (flag bit `1` = literal byte, `0` = 12-bit offset + 4-bit length+3 back-reference), then rotates each byte right by 1 bit.
- `.SPD`: when the entry is longer than `0x14` bytes and does not start with `SPDC`/`SPD8`, subtracts `(header[0x12] + header[0x10]) & 0xFF` from bytes `0..3` and returns the patched header if it matches `SPDC`, `SPD8`, or `SPD7`.
- All other extensions: returned as raw bytes.

---

## Validation Rules

1. `file_size >= 16`.
2. Signature at `0x00..0x04` must equal `b"TCD1"`.
3. `0 < count < 0x40000`.
4. `16 <= index_offset <= file_size` and `(count + 1) * 4 <= file_size - index_offset`.
5. `16 <= names_offset <= file_size`.
6. The names table must contain exactly `count` null-terminated entries.
7. Every entry must satisfy `offsets[i + 1] >= offsets[i]`, `offset <= file_size`, and `size <= file_size - offset`.
