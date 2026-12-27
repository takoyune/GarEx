# Tanaka Tatsuhiro Engine Archive (`MBF`) Specification

## Overview

The `MBF` archive format (`.mbf`) is a flat (non-hierarchical) graphic archive container used by Tanaka Tatsuhiro's engine. It stores variable-length CP932-encoded entry names in an index table followed by contiguous self-describing `BC` or `$SEQ` payload chunks.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcMBF.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcMBF.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (0x20 = 32 bytes at 0x00):                           |
| - Magic Signature (4 bytes ASCII: "MBF0" or "MBF1")         |
| - Entry Count (int32 LE, valid range: 1..0x3FFFF)           |
| - Data Offset (uint32 LE, start of payload chunks)          |
| - Flags (uint8 at 0x0C; bit 0 skips first index record)     |
| - Reserved / Padding (0x0D..0x1F, 19 bytes)                 |
+-------------------------------------------------------------+
| Directory Index Table at 0x20 (variable-length records):    |
| - Record Length (uint16 LE, >= 3, includes 2-byte length)   |
| - Entry Name (record_length - 2 bytes, CP932 / NUL-trimmed) |
+-------------------------------------------------------------+
| Optional Padding / Gap up to data_offset                    |
+-------------------------------------------------------------+
| Payload Chunks at data_offset (contiguous, self-sized):     |
| - "BC"   + uint32 LE chunk_size + body (type: "image")      |
| - "$SEQ" + uint32 LE chunk_size + body (type: inferred)     |
+-------------------------------------------------------------+
```

---

## Header Fields (`0x20` bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"MBF0"` (`0x3046424D` LE) or `"MBF1"` (`0x3146424D` LE). Writer emits `"MBF0"`. |
| `0x04` | 4 | `int32` | Number of directory entries (`count`). Must satisfy `1 <= count < 0x40000`. |
| `0x08` | 4 | `uint32` | Absolute file offset (`data_offset`) where payload chunks begin. |
| `0x0C` | 1 | `uint8` | Flags byte. When `(flags & 1) != 0` and `count > 1`, the first variable-length index record at `0x20` is skipped and `count` is decremented by `1`. |
| `0x0D` | 19 | `byte[19]` | Reserved/padding bytes (zeroed when writing). |

---

## Directory Index Table

Starting at `index_offset = 0x20` (after skipping the optional leading record when `(flags & 1) != 0 && count > 1`):

For each of the remaining `count` entries:

| Offset (relative) | Size | Type | Description |
|---|---|---|---|
| `0x00` | 2 | `uint16` | Total record length (`name_length`). Must satisfy `name_length >= 3`. |
| `0x02` | `name_length - 2` | `byte[]` | Entry filename encoded in Shift-JIS (`cp932`), truncated at the first NUL byte if present. Must decode to a non-empty string. |

After reading all records:
- `index_offset <= data_offset <= file_size` (index must not overlap payloads or extend past EOF).

---

## Payload Chunks

Starting at `data_offset`, each entry maps sequentially to a self-describing chunk:

1. **`BC` chunk** (signature `b"BC"` at `data_offset`):
   - `size` is read as `uint32 LE` at `data_offset + 2`.
   - Must satisfy `size >= 6` and `size <= file_size - data_offset`.
   - Entry `type` is set to `"image"`.

2. **`$SEQ` chunk** (signature `b"$SEQ"` at `data_offset`):
   - `size` is read as `uint32 LE` at `data_offset + 4`.
   - Must satisfy `size >= 8` and `size <= file_size - data_offset`.
   - Entry `type` is inferred from the filename extension.

Any other chunk signature is rejected with `CorruptArchiveError`. After each entry, `data_offset` advances by `size`.

---

## Archive Creation (`can_write = True`)

Archive writing emits the `MBF0` header (`flags = 0`, reserved bytes zeroed), variable-length CP932 NUL-terminated index records (`name_length = len(encoded_name) + 3`), and contiguous raw payload chunks.

Because the MBF directory index does not store entry sizes independently of chunk headers, every input file passed to `create()` must be a valid self-sized `BC` or `$SEQ` chunk whose embedded `uint32 LE` size matches the file length exactly.
