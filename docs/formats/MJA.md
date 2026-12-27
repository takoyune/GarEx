# Artemis Engine Animation Archive (`MJA`) Specification

## Overview

The `MJA` format is a flat, uncompressed, sequential chunk container used by the **Artemis engine** for animation resources (`.mja`). It begins with the 4-byte ASCII signature `MJA0` (`0x30414A4D` little-endian), followed by an entry count and a sequence of length-prefixed frame payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Artemis/ArcMJA.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Artemis/ArcMJA.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (8 bytes at 0x00):                                   |
| - Magic Signature: "MJA0" (4 bytes, 0x30414A4D LE)          |
| - Entry Count (int32 LE)                                    |
+-------------------------------------------------------------+
| Sequential Frame Chunks (starting at 0x08 until EOF):       |
|   Per Chunk:                                                |
|   - Payload Size (uint32 LE, 4 bytes)                       |
|   - Raw Payload Data (Size bytes)                           |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `MJA0` (`0x30414A4D` little-endian). |
| `0x04` | 4 | `int32` | Number of animation frames (`count`). Must satisfy `0 < count < 0x40000`. |

---

## Entry Naming & Type Detection

`MJA` stores no filenames inside the container. Entries are synthesized sequentially from the archive's base filename (without extension):

```
{base_name}#{index:04d}{ext}
```

When a chunk payload contains at least 4 bytes, its leading magic signature is inspected to determine the file extension and GarEx entry type:

| Leading Bytes | Extension | Type |
|---|---|---|
| `\x89PNG` | `.png` | `image` |
| `\xff\xd8\xff` | `.jpg` | `image` |
| `GIF8` | `.gif` | `image` |
| `BM` | `.bmp` | `image` |
| `OggS` | `.ogg` | `audio` |
| `RIFF....WEBP` | `.webp` | `image` |
| `RIFF....WAVE` | `.wav` | `audio` |
| *(otherwise)* | *(none)* | `unknown` |

All entries are uncompressed (`packed_size = None`).

---

## Validation Rules

1. `file_size >= 8`.
2. Signature bytes at `0x00..0x04` must equal `b"MJA0"`.
3. `0 < count < 0x40000`.
4. Every chunk at offset `p < file_size` must have `p + 4 <= file_size` for its `uint32` size field.
5. Every chunk payload must satisfy `(p + 4) + size <= file_size`.
6. At least one chunk must be present in the archive body.
