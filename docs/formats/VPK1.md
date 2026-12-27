# Tanaka Tatsuhiro Audio Archive (`VPK1` / `VPK0`) Specification

## Overview

The `VPK1` format (and its earlier `VPK0` variant) is a flat, uncompressed audio archive container used by **Tanaka Tatsuhiro's** game engine (`.vpk`). It stores a 32-byte (`0x20`) header followed by a fixed-stride directory table describing WAV audio clips and their byte offsets and sizes within the file.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcVPK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Tanaka/ArcVPK.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (0x20 / 32 bytes at 0x00):                           |
| - Magic Signature: "VPK1" or "VPK0" (4 bytes)               |
| - Data Size (uint32 LE, at +0x04)                           |
| - Entry Count (int32 LE, at +0x08)                          |
| - Index Size (uint32 LE, at +0x0C)                          |
| - Reserved / Padding (16 bytes, at +0x10..+0x1F)            |
+-------------------------------------------------------------+
| Index Table (index_size bytes at 0x20):                     |
|   VPK1 (version 1): 0x14 (20) bytes per entry               |
|   VPK0 (version 0): 0x10 (16) bytes per entry               |
+-------------------------------------------------------------+
| Raw Audio Payloads (starting at 0x20 + index_size)          |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature: `VPK1` (`0x314B5056` LE, version 1) or `VPK0` (`0x304B5056` LE, version 0). |
| `0x04` | 4 | `uint32` | Non-index size of the archive (`file_size - index_size`), including the 32-byte header and payload bytes. |
| `0x08` | 4 | `int32` | Number of archive entries (`count`). Must satisfy `0 < count < 0x40000`. |
| `0x0C` | 4 | `uint32` | Size of the index table in bytes (`index_size`). |
| `0x10` | 16 | `byte[16]` | Reserved header bytes (zero-filled on write). |

---

## Index Entry Layout

### `VPK1` (version 1, `0x14` / 20 bytes per entry)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Null-terminated ASCII/CP932 name prefix (must decode to non-empty text). |
| `0x04` | 2 | `uint16` | First numeric identifier (`n1`). |
| `0x06` | 2 | `uint16` | Second numeric identifier (`n2`). |
| `0x08` | 4 | `uint32` | Third numeric identifier (`n3`). |
| `0x0C` | 4 | `uint32` | Absolute byte offset of entry payload in archive. |
| `0x10` | 4 | `uint32` | Uncompressed payload size in bytes. |

Formatted entry filename:

```
{name}_{n1:02d}_{n2}_{n3:03d}.wav
```

### `VPK0` (version 0, `0x10` / 16 bytes per entry)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 2 | `char[2]` | Null-terminated ASCII/CP932 name prefix (must decode to non-empty text). |
| `0x02` | 2 | `uint16` | First numeric identifier (`n1`). |
| `0x04` | 4 | `uint32` | Second numeric identifier (`n2`). |
| `0x08` | 4 | `uint32` | Absolute byte offset of entry payload in archive. |
| `0x0C` | 4 | `uint32` | Uncompressed payload size in bytes. |

Formatted entry filename:

```
{name}_{n1:02d}_{n2:03d}.wav
```

---

## Compression & Container Properties

- Flat (non-hierarchical) audio archive.
- Uncompressed raw payloads (`packed_size = None`).
- All entries are typed as `audio` (`.wav`).

---

## Validation Rules

1. `file_size >= 0x20`.
2. Signature at `0x00..0x04` must be `b"VPK1"` or `b"VPK0"`.
3. `0 < count < 0x40000`.
4. `data_size + index_size == file_size`.
5. `data_offset = 0x20 + index_size` must satisfy `0x20 < data_offset < file_size`.
6. `index_size >= count * entry_size` (`0x14` for `VPK1`, `0x10` for `VPK0`).
7. Every entry's decoded name prefix must be non-empty.
8. Every entry's byte range must satisfy `data_offset <= offset <= file_size` and `size <= file_size - offset`.

---

## Writing (`VPK1`)

Creation writes version 1 (`VPK1`) archives:
- Requires `0 < count < 0x40000` and non-empty total payload so that `data_offset < file_size`.
- Filenames matching `{prefix}_{n1}_{n2}_{n3}.wav` (with a 1..4 byte CP932 prefix, `0 <= n1 <= 0xFFFF`, `0 <= n2 <= 0xFFFF`, `0 <= n3 <= 0xFFFFFFFF`) preserve their exact `(prefix, n1, n2, n3)` tuple for lossless round-tripping.
- Other filenames derive a 1..4 byte prefix from the basename stem and assign `(n1=0, n2=0, n3=index)` (1-based).
- Header `reserved` bytes are zero-filled; `data_size = total_size - index_size`.
