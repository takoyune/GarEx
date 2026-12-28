# Archive Resource Container (`PKG/ARCHIVE`) Specification

## Overview

`PKG/ARCHIVE` is the resource container format used by Archive (e.g. *Marchen Maid Jigoku*). It stores an indexed table of unnamed entries (synthesized as `<base_name>#NNNN`) and reuses the layered compression schemes from Tail's `CAF` archive format (`PREN`/`RP`, `CFP0`, and `HP`).

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Tail/ArcPKG.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Tail/ArcPKG.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
| - Magic: "PKG " (4 bytes, 0x20474B50 LE)                    |
| - Entry Count (int32 LE)                                    |
+-------------------------------------------------------------+
| Index Table (count * 8 bytes at 0x08):                      |
| For i = 0 .. count - 1:                                     |
|   - Offset (uint32 LE)                                      |
|   - Size   (uint32 LE)                                      |
+-------------------------------------------------------------+
| Entry Payloads                                              |
|   Raw or layered-compressed streams (PREN / RP / CFP0 / HP) |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"PKG "` (`0x20474B50` LE). |
| `0x04` | 4 | `int32` | Number of entries (`count`). Must satisfy `0 < count < 0x40000`. |

---

## Index Entries

Starting at offset `0x08`, `count` consecutive 8-byte records describe each entry:

| Relative Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Absolute payload offset in the archive. |
| `0x04` | 4 | `uint32` | Stored payload size in bytes. |

### Entry Naming and Type Inference

- Names are synthesized from the archive filename stem (`base_name`) as `"{base_name}#{i:04d}"` (zero-padded 4-digit index).
- If `base_name` equals `"cg"` (case-insensitive), entry type is `"image"`.
- Otherwise, entry type is inferred from leading payload signature bytes when recognizable, or `"unknown"`.

---

## Entry Compression (Inherited from `CafOpener`)

`PkgOpener` inherits `OpenEntry` from `CafOpener`, which iteratively unwraps a stream while its leading 4-byte little-endian signature matches one of the following unpackers:

| Signature | Hex (LE) | Scheme | Description |
|---|---|---|---|
| `"PREN"` | `0x4E455250` | RLE | Byte-wise RLE with configurable escape code at `0x0C` (unpacked size `int32` at `0x08`, stream starts at `0x10`). If `count > 2`, a literal value byte follows; otherwise `rle_code` is repeated. |
| `"RP\x00\x00"` | `0x00005052` | RLE | Same decoder as `"PREN"`. |
| `"CFP0"` | `0x30504643` | LZ/RLE | Command stream after `int32` unpacked size at `0x08`: `0` (uint8 literal run), `1` (int32 literal run), `2` (uint8 RLE), `3` (int32 RLE), `6` (uint16 offset, uint16 length back-reference), `15` (EOF). |
| `"HP\x00\x00"` | `0x00005048` | Huffman | Bitstream Huffman decoder with `unpacked_size`, `root_token`, `node_count`, `packed_count` (`int32` each at `0x08`), followed by `node_count + root_token - 0xFF` triples `(node, left, right)`. |

Unwrapping stops when the resulting buffer no longer begins with any of those signatures.

---

## Capabilities

- **Read / List / Extract**: Supported (`PKG/ARCHIVE`).
- **Create / Write**: Not supported (`can_write = False`).
- **Hierarchical paths**: No (`is_hierarchic = False`).

---

## Validation Rules

1. `file_size >= 8` and magic at `0x00` equals `b"PKG "`.
2. `0 < count < 0x40000`.
3. `data_start = 8 + count * 8` must satisfy `data_start <= file_size`.
4. For every entry `i` in `0..count - 1`:
   - `offset >= 0`, `size >= 0`, `offset <= file_size`, `size <= file_size - offset`.
   - If `size > 0`, `offset >= data_start` (payload must not overlap header or index table).
5. Decompression routines enforce bounded unpacked sizes, finite layer depth, valid command tags, valid back-reference offsets, and cycle-safe Huffman tree traversal, raising `CorruptArchiveError` on violation.
