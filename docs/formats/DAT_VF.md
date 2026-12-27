# LiveMaker Resource Archive (`DAT/vf`) Specification

## Overview

`DAT/vf` is the hierarchical resource archive format used by the LiveMaker visual novel engine. Archives may be stored as standalone `.dat` files with an inline index, split across a `.dat` body paired with a companion `.ext` index file, or appended as an overlay inside a self-extracting `.exe` executable.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/LiveMaker/ArcVF.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/LiveMaker/ArcVF.cs)

---

## Binary Layout

```
+-------------------------------------------------------------------+
| Header at base_offset (10 bytes)                                  |
| - +0x00: Magic b"vff\x00" (uint32 LE = 0x00666676)                |
| - +0x04: Version / reserved (uint16 LE)                           |
| - +0x06: Entry count (int32 LE)                                   |
+-------------------------------------------------------------------+
| Encrypted Filenames Table at base_offset + 0x0A                   |
| - Repeated `count` times:                                         |
|   - +0x00: name_length (uint32 LE, 1 <= name_length <= 0x100)     |
|   - +0x04: name_bytes[name_length] XOR TpRandom(0x75D6EE39)       |
|            (decoded as CP932 / Shift-JIS)                         |
+-------------------------------------------------------------------+
| Encrypted Offsets Table ((count + 1) * 8 bytes)                   |
| - TpRandom reset to 0                                             |
| - Repeated `count + 1` times:                                     |
|   - int64 LE XOR (int32)TpRandom.GetRand32()                      |
|   - Entry i offset = base_offset + decoded[i]                     |
|   - Entry i size   = decoded[i + 1] - decoded[i]                  |
+-------------------------------------------------------------------+
| Entry Flags Table (`count` bytes)                                 |
| - 1 byte per entry:                                               |
|   - 0: zlib-compressed (packed)                                   |
|   - 1: raw (uncompressed, unscrambled)                            |
|   - 2: chunk-scrambled only                                       |
|   - 3: chunk-scrambled, then zlib-compressed                      |
+-------------------------------------------------------------------+
| Entry Payloads                                                    |
| - Located at each entry's (offset, size) within the archive       |
+-------------------------------------------------------------------+
```

### Header (`0x0A` = 10 bytes)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `b"vff\x00"` (`0x00666676` little-endian). |
| `0x04` | 2 | `uint16` | Format version / reserved bytes. |
| `0x06` | 4 | `int32` | Number of entries in the archive (`count`). |

### Companion Index & Self-Extracting Mode

- **Inline `.dat`**: Magic starts at offset `0`; index and payloads reside in the same `.dat` file.
- **Companion `.ext`**: When a `.dat` file does not begin with `b"vff\x00"`, the loader checks for a sibling `.ext` file containing the header and index tables (`base_offset = 0`).
- **Self-extracting `.exe`**: When the file has extension `.exe` and starts with `MZ` (`0x5A4D`), the loader locates the PE overlay offset (`base_offset`) and reads the `vff\0` header from there.

---

## Obfuscation & Compression

### Index PRNG (`TpRandom`)

Initialized with seed `0x75D6EE39` and state `current = 0`. Each step computes:

```
current = (current + (current << 2)) & 0xFFFFFFFF
current = (current + seed) & 0xFFFFFFFF
return current
```

- For filenames, each byte is XORed with `get_rand32() & 0xFF`.
- Before reading offsets, `current` is reset to `0`. Each `int64` offset is XORed with the **signed 32-bit** cast of `get_rand32()` (sign-extended to 64 bits).

### Chunk Scrambling (`TpScramble` / `ReshuffleStream`)

Scrambled entries (`flags` `2` or `3`) begin with an 8-byte header:

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `int32` | `chunk_size` (must be `> 0`). |
| `0x04` | 4 | `uint32` | Raw seed; effective seed is `raw_seed ^ 0xF8EA`. |

Entries of length `<= 8` bytes decode to empty output (`b""`). Otherwise, the remaining payload is split into `count = ((length - 1) // chunk_size) + 1` chunks and reassembled using the permutation produced by `TpScramble` (xorshift32-seeded 5-word multiply-with-carry generator with factors `2111111111`, `1492`, `1776`, `5115`, warmed up for 19 iterations).

### Compression

Packed entries (`flags` `0` or `3`) are zlib-compressed streams decompressed with bounded output size (`safe_zlib_decompress`) after descrambling.

---

## Validation Constraints

- File extension must be `.dat` or `.exe` (with optional sibling `.ext` index for `.dat`).
- Header magic must be `b"vff\x00"`.
- `1 <= count <= 0x40000` (262,144).
- `1 <= name_length <= 0x100` (256) for every entry.
- All offset/flags tables must fit inside the index stream.
- Every entry must satisfy `offset >= 0`, `size >= 0`, and `offset + size <= archive_size`.
- Scrambled entries must have `chunk_size > 0` and valid chunk positions within the payload.

---

## Aliases

- Canonical tag: `DAT/vf`
- Aliases: `VF`, `LIVEMAKER`, `LIVEMAKER/VF`
- Extensions: `.dat`, `.exe` (companion `.ext` index)
- Write support: Read-only (`can_write = False`)
