# Ivory SG/cOBJ Format Specification

## Overview

The `SG/cOBJ` format is a flat multi-frame image container used by **Ivory** games. It starts with an 8-byte `fSGX` container header followed by a sequence of `cOBJ` object chunks. Each `cOBJ` chunk that embeds an `fSG ` image payload at chunk offset `0x10` is exposed as a numbered image entry (`<base_name>#<index>`).

- **Developer / Engine**: Ivory
- **Tag**: `SG/cOBJ`
- **Aliases**: *(none)*
- **Default Extension**: `.sg`
- **Read/Write**: Read-only (`can_write = False`)
- **Upstream Reference**: [GARbro ArcSG.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Ivory/ArcSG.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Container Header (8 bytes):                                       |
|   0x00: magic = "fSGX" (4 bytes ASCII, 0x58475366 LE)             |
|   0x04: header_field (uint32 LE; skipped by upstream parser)      |
+-------------------------------------------------------------------+
| Sequence of cOBJ Chunks (starting at offset 0x08):                |
|   Repeated while offset < file_size and magic == "cOBJ":          |
|     +0x00: magic = "cOBJ" (4 bytes ASCII)                         |
|     +0x04: obj_size (uint32 LE; total chunk size; 0 terminates)   |
|     +0x08: reserved / object metadata (8 bytes)                   |
|     +0x10: payload (if obj_size >= 0x18 and starts with "fSG "):  |
|       +0x10: frame_magic = "fSG " (4 bytes ASCII, 0x20475366 LE)  |
|       +0x14: frame_size (uint32 LE; entry size starting at +0x10) |
|       +0x18: remaining frame data                                 |
+-------------------------------------------------------------------+
```

---

## Container Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"fSGX"` (`0x58475366` LE). |
| `0x04` | `uint32 LE` | `header_field` | Ignored by the upstream container opener, which begins chunk scanning at offset `0x08`. |

---

## `cOBJ` Chunk & Frame Entries

Starting at byte offset `0x08`, chunks are scanned sequentially while `offset < file_size` and the 4 bytes at `offset` equal `b"cOBJ"`:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `char[4]` | `magic` | Chunk identifier `b"cOBJ"`. |
| `+0x04` | `uint32 LE` | `obj_size` | Total byte length of this `cOBJ` chunk (including the `cOBJ` header). A value of `0` stops scanning. |
| `+0x08` | `uint8[8]` | `reserved` | Opaque chunk metadata preceding the embedded payload. |
| `+0x10` | `char[4]` | `frame_magic` | When equal to `b"fSG "`, this chunk contains an extractable image frame. Non-`fSG ` `cOBJ` chunks are skipped by advancing `offset += obj_size`. |
| `+0x14` | `uint32 LE` | `frame_size` | Size in bytes of the extracted `fSG ` entry, measured from chunk offset `+0x10`. |

### Entry Metadata

- **Name**: `f"{base_name}#{index}"`, where `base_name` is the archive filename without its extension (`Path.stem`) and `index` is the zero-based count of previously collected `fSG ` entries.
- **Type**: `"image"`
- **Offset**: `chunk_offset + 0x10` (the extracted entry includes the `fSG ` header itself).
- **Size**: `frame_size` (read from `chunk_offset + 0x14`).

---

## Encryption & Compression

The `SG/cOBJ` container layer has **no encryption** and **no compression**. Embedded `fSG ` image frames are returned verbatim.

---

## Write Support

Read-only (`can_write = False`). The upstream format marks `CanWrite = false`, and the exact semantics of header bytes `0x04..0x07` and `cOBJ` bytes `+0x08..+0x0F` are not specified by the upstream container reader.

---

## Bounds & Validation

- File size must be at least `8` bytes and start with `b"fSGX"`.
- A `cOBJ` chunk with fewer than `8` bytes remaining raises `CorruptArchiveError`.
- `obj_size == 0` terminates chunk iteration (matching upstream).
- Non-zero `obj_size` must satisfy `8 <= obj_size <= file_size - offset`, preventing backwards/infinite loops and out-of-bounds chunk lengths.
- For chunks starting with `b"fSG "` at `+0x10`, `frame_size` must satisfy `frame_size <= obj_size - 0x10` and `frame_size <= file_size - entry_offset`.
- Frame count is capped at `0x10000` (`65,536`) entries.
- At least one valid `fSG ` entry must be present; otherwise `CorruptArchiveError` is raised.
- Entry reads verify `0 <= offset <= file_size` and `0 <= size <= file_size - offset`.
