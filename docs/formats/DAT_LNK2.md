# Ail DAT/LNK2 Format Specification

## Overview

The `DAT/LNK2` format is a flat, non-hierarchical resource archive used by **Ail** games (`.dat` files). It extends the base Ail `DAT/Ail` index format with a 4-byte `LNK2` signature and a doubled slot count field. Entries do not store filenames; they are numbered sequentially from the archive's base name and optionally receive detected extensions based on their payload magic bytes.

- **Developer / Engine**: Ail
- **Tag**: `DAT/LNK2`
- **Default Extension**: `.dat`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream References**:
  - [GARbro ArcLNK2.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Ail/ArcLNK2.cs)
  - [GARbro ArcAil.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Ail/ArcAil.cs) (base `DatOpener` index and LZSS decoder)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (8 bytes):                                                 |
|   0x00: signature = "LNK2" (4 bytes ASCII, 0x324B4E4C LE)         |
|   0x04: pair_count (int32 LE; slot_count = pair_count * 2)        |
+-------------------------------------------------------------------+
| Index Table (starting at 0x08, slot_count * 4 bytes):             |
|   Repeated slot_count times:                                      |
|     +0x00: raw_size (uint32 LE; 0 or 0xFFFFFFFF = empty/skip)     |
+-------------------------------------------------------------------+
| Entry Data Region (starting at 0x08 + slot_count * 4):            |
|   Sequential raw entries for each non-skipped slot:               |
|     Variant A — LZSS-compressed ((u32[0:4] & 0xFFFF) == 1):       |
|       +0x00: flag (uint16 LE = 1)                                 |
|       +0x02: unpacked_size (uint32 LE)                            |
|       +0x06: LZSS-compressed payload (raw_size - 6 bytes)         |
|     Variant B — Uncompressed with 4-byte header:                  |
|       +0x00: 0x00000000 OR bytes[4:8] == "OggS"                   |
|       +0x04: payload (raw_size - 4 bytes)                         |
|     Variant C — Uncompressed with 6-byte header:                  |
|       +0x00: 6-byte prefix (raw_size >= 6)                        |
|       +0x06: payload (raw_size - 6 bytes)                         |
|     Variant D — Tiny entry (raw_size < 6):                        |
|       +0x00: payload (raw_size bytes, no header stripped)         |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `signature` | Must equal `b"LNK2"` (`0x324B4E4C` LE). |
| `0x04` | `int32 LE` | `pair_count` | Half the index slot count. `slot_count = pair_count * 2` must satisfy `0 < slot_count < 0x40000`. |

---

## Index Table

The index table begins immediately after the 8-byte header at offset `0x08` and contains `slot_count` consecutive `uint32 LE` values representing the raw byte size of each entry slot.

- A slot value of `0` or `0xFFFFFFFF` is treated as unused and skipped.
- Non-skipped slots are placed contiguously starting at `data_offset = 8 + slot_count * 4`.
- Entries are named `{archive_stem}#{slot_index:05d}` (using the original slot index `0..slot_count-1`).
- At least one non-skipped entry must be present.
- Trailing bytes after the last entry (`file_size - end_offset`) must not exceed `0x80000` (512 KiB).

---

## Per-Entry Header & File Type Detection

For each entry whose `raw_size >= 6`:

1. Read `sig = uint32_le` at `entry.raw_offset`.
2. Initialize `extra = 6`.
3. If `(sig & 0xFFFF) == 1`:
   - Entry is **LZSS-compressed**.
   - `unpacked_size = uint32_le` at `entry.raw_offset + 2`.
4. Else if `sig == 0` or the 4 bytes at `entry.raw_offset + 4` equal `b"OggS"`:
   - `extra = 4` (uncompressed).
5. Advance `payload_offset = entry.raw_offset + extra`, `payload_size = entry.raw_size - extra`.
6. Peek up to 4 bytes of the decoded payload (for compressed entries, decompress up to 4 bytes from at most 16 bytes of compressed input) to detect common media types:
   - `0xBA010000` (LE) → type `"video"`, extension `.mpg`.
   - `OggS` → type `"audio"`, extension `.ogg`.
   - `RIFF` → type `"audio"`, extension `.wav`.
   - `\x89PNG` → type `"image"`, extension `.png`.
   - `BM` → type `"image"`, extension `.bmp`.
   - `\xFF\xD8\xFF` → type `"image"`, extension `.jpg`.
   - `GIF8` → type `"image"`, extension `.gif`.
   - `fLaC` → type `"audio"`, extension `.flac`.
   - `DDS ` → type `"image"`, extension `.dds`.

---

## Compression (Custom Reversed-Bit LZSS)

Compressed entries use a 4096-byte ring buffer LZSS variant with **reversed control bit polarity** compared to standard Okumura LZSS:

- Ring buffer size: `0x1000` (4096 bytes), masked with `0xFFF`.
- Initial write position: `frame_pos = 0xFEE`.
- Initial buffer contents: bytes `0x000..0xFED` filled with `0x20` (ASCII space); bytes `0xFEE..0xFFF` filled with `0x00`.
- Control byte is consumed LSB-first (shifted right each iteration, reloaded when `(ctl & 0x100) == 0` with `ctl = byte | 0xFF00`):
  - Bit `0` → **Literal byte**: read 1 byte, append to output and ring buffer.
  - Bit `1` → **Back-reference**: read 2 bytes `(lo, hi)`:
    - `offset = lo | ((hi & 0xF0) << 4)`
    - `count = (hi & 0x0F) + 3`
    - Copy `count` bytes from `frame[offset]` into both output and `frame[frame_pos]`, wrapping both indices with `& 0xFFF`.

---

## Creation (Write Support)

The native creator produces valid uncompressed `DAT/LNK2` archives:

1. Validates `1 <= len(files) < 0x40000`.
2. Computes `pair_count = (len(files) + 1) // 2` and `slot_count = pair_count * 2` (padding the last slot with `0` if `len(files)` is odd).
3. For each payload:
   - If the payload starts with `b"OggS"`, writes a 4-byte prefix `b"\x00\x00\x00\x00"`.
   - Otherwise, writes a 6-byte prefix `b"\x00\x00\x00\x01\x00\x00"`.
   - Ensures `len(prefix) + len(payload) < 0xFFFFFFFF` (avoiding the sentinel value).
4. Writes the 8-byte header, the `slot_count` size entries, and the prefixed payloads.

Because `DAT/LNK2` stores no filenames, entries are recovered by slot order as `{archive_stem}#{i:05d}` (with detected extension if applicable).

---

## Bounds & Validation

- File size must be at least 12 bytes (8-byte header + at least one 4-byte slot).
- `signature` must equal `b"LNK2"`.
- `pair_count > 0` and `pair_count * 2 < 0x40000`.
- `data_offset = 8 + slot_count * 4` must be strictly less than `file_size`.
- Every non-skipped entry must satisfy `offset + size <= file_size`.
- At least one non-skipped entry must exist, and trailing slack `file_size - end_offset` must be `<= 0x80000`.
- Declared LZSS `unpacked_size` must not exceed `DEFAULT_MAX_DECOMPRESS_SIZE` (256 MiB).
- Any violation raises `CorruptArchiveError`.
