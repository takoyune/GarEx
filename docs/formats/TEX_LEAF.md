# Leaf Textures Archive (`TEX/LEAF`) Specification

## Overview

The `TEX/LEAF` format (`.tex`) is a flat, uncompressed texture archive used by Leaf visual novels. A 32-byte header identifies the format with the `TEX ` signature, the `PACK0.02` version tag, and the entry count, followed by a fixed-size directory table and contiguous raw entry payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcTEX.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcTEX.cs)

---

## Binary Layout

```
+-------------------------------------------------------------------+
| Header (0x20 = 32 bytes at 0x00):                                 |
| - Signature (4 bytes ASCII: "TEX ", uint32 LE = 0x20584554)       |
| - Version Tag (8 bytes ASCII: "PACK0.02")                         |
| - Entry Count (int32 LE at 0x0C)                                  |
| - Reserved (16 bytes at 0x10..0x1F, zero-filled on creation)      |
+-------------------------------------------------------------------+
| Directory Table at 0x20 (0x28 = 40 bytes * count)                 |
| - Name (0x20 = 32 bytes, CP932/Shift-JIS, null-padded)            |
| - Relative Offset (uint32 LE, relative to base_offset)            |
| - Size (uint32 LE, uncompressed byte length)                      |
+-------------------------------------------------------------------+
| Entry Payloads starting at base_offset = 0x20 + 0x28 * count      |
+-------------------------------------------------------------------+
```

### Header (`0x00` - `0x1F`)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature: `TEX ` (`0x20584554` LE). |
| `0x04` | 8 | `char[8]` | Version string: `PACK0.02`. |
| `0x0C` | 4 | `int32` LE | Number of entries (`0 < count < 0x40000`). |
| `0x10` | 16 | `byte[16]` | Reserved header bytes (zero-filled on write). |

### Directory Entry Record (`0x28` = 40 bytes each)

Starting at offset `0x20`:

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 32 (`0x20`) | `char[32]` | Flat entry filename (CP932 / Shift-JIS, null-terminated/padded). Must be non-empty. |
| `0x20` | 4 | `uint32` LE | Offset relative to `base_offset = 0x20 + 0x28 * count`. |
| `0x24` | 4 | `uint32` LE | Stored and uncompressed entry size in bytes. |

---

## Compression & Encryption

None. Entries are stored verbatim as raw byte payloads starting at `base_offset + relative_offset`.

---

## Creation

Native archive creation (`create`) is supported:
- Writes the 32-byte header (`TEX ` + `PACK0.02` + `count` + 16 zero bytes).
- Writes one 40-byte directory record per input file using flat basenames encoded in CP932 (1..32 bytes).
- Rejects empty input lists, entry counts `>= 0x40000`, names outside 1..32 CP932 bytes, and payloads or relative offsets exceeding `uint32` bounds.
- Concatenates raw payloads starting at `base_offset`.

---

## Validation Rules

- `probe()` verifies stream length `>= 0x48`, signature `b"TEX "`, version `b"PACK0.02"`, `0 < count < 0x40000`, `base_offset <= file_size`, and a non-empty, in-bounds first entry.
- `list_entries()` and `read_entry()` enforce strict header, count, index size, entry name, and offset/size bounds checks, raising `CorruptArchiveError` on any violation.
