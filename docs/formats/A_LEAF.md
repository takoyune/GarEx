# Leaf Resource Archive (`A/Leaf`) Specification

## Overview

The `A/Leaf` format (`.a`) is a flat resource container archive used by Leaf visual novels. Following a 4-byte header, a fixed-size directory table describes entry names, compression/encryption key bytes, sizes, and offsets relative to the end of the directory table.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcA.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Leaf/ArcA.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (4 bytes at 0x00):                                   |
| - Signature (uint16 LE = 0xAF1E)                            |
| - Entry Count (uint16 LE)                                   |
+-------------------------------------------------------------+
| Directory Table at 0x04 (0x20 = 32 bytes * count)           |
| - Name (0x17 = 23 bytes, CP932/Shift-JIS, null-padded)      |
| - Key (uint8, non-zero => LZSS compressed)                  |
| - Stored Size (uint32 LE)                                   |
| - Relative Offset (uint32 LE, from base_offset)             |
+-------------------------------------------------------------+
| Entry Payloads starting at base_offset = 4 + 0x20 * count   |
+-------------------------------------------------------------+
```

### Header (Offset `0x00` - `0x03`)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 2 | `uint16` LE | Signature: `0xAF1E` (`\x1E\xAF`). |
| `0x02` | 2 | `uint16` LE | Number of entries (`0 < count < 0x40000`). |

### Directory Entry Record (`0x20` = 32 bytes each)

Starting at offset `0x04`:

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 23 (`0x17`) | `char[23]` | Entry name (CP932 / Shift-JIS, null-terminated/padded). Must be non-empty. |
| `0x17` | 1 | `uint8` | Key / packing flag: `0` = raw, non-zero = LZSS-compressed (and `0x7F..0x89` enables post-decompression image decryption). |
| `0x18` | 4 | `uint32` LE | Stored size in bytes. |
| `0x1C` | 4 | `uint32` LE | Offset relative to `base_offset = 4 + 0x20 * count`. |

---

## Compression & Image Decryption

### LZSS Compression

When `Key != 0`:
- The first 4 bytes at `entry.offset` store `unpacked_size` (`uint32` LE).
- The remaining `stored_size - 4` bytes are compressed with standard Okumura 1989 LZSS (`frame_size=0x1000`, `frame_init_pos=0xFEE`, `frame_fill=0x00`).
- Output size is bounded by `unpacked_size` and `DEFAULT_MAX_DECOMPRESS_SIZE` (256 MiB).

### Post-LZSS Image Decryption

When `0x7F <= Key <= 0x89` and `unpacked_size > 0x20`, the decompressed buffer is inspected as a Leaf image header:
- `width = uint32 LE` at `0x00`
- `height = uint32 LE` at `0x04`
- `type = uint16 LE` at `0x10`
- `bits = uint16 LE` at `0x12`

If `type == 1`, `bits == 0x20`, `image_size = width * height > 0`, and `0x20 + image_size * 4 <= unpacked_size`, each pixel starting at `0x20` is decoded with `key_nibble = Key & 0x0F`:

```
a = data[dst + 3]
b = (b + data[dst + 0] + a - key_nibble) & 0xFF
g = (g + data[dst + 1] + a - key_nibble) & 0xFF
r = (r + data[dst + 2] + a - key_nibble) & 0xFF
data[dst + 0..3] = [b, g, r, 0]
```

---

## Validation Rules

- `probe()` checks that the stream extension (if available) is `.a`, signature is `0xAF1E`, `0 < count < 0x40000`, `base_offset <= file_size`, and the first entry has a non-empty name and valid bounds.
- `list_entries()` and `read_entry()` validate header bounds, entry name non-emptiness, offset/size overflow against `file_size`, `stored_size >= 4` for packed entries, and `unpacked_size <= DEFAULT_MAX_DECOMPRESS_SIZE`.
