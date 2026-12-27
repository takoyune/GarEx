# BELL-DA DAT/BLD Format Specification

## Overview

The `DAT/BLD` format is a flat (non-hierarchical) resource archive used by **BELL-DA** games (`.dat` / `.bld` files). It consists of a 16-byte header starting with `BLD0`, contiguous entry payloads starting at offset `0x10`, and a fixed-stride directory index table located at `index_offset`. Entry extraction inherits the compression and scrambling logic of MAIKA `DAT/MK2` archives (`C1`/`D1`/`E1`/`F1` wrappers with Okumura LZSS and optional `BPR01`/`BPR02` RLE post-processing).

- **Developer / Engine**: BELL-DA
- **Tag**: `DAT/BLD`
- **Aliases**: *(none)*
- **Extensions**: `.dat`, `.bld`
- **Read/Write**: Read & Write (`can_write = True` — GarEx native extension; upstream opener is read-only)
- **Upstream References**:
  - [GARbro ArcDAT.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/BellDa/ArcDAT.cs)
  - [GARbro ArcMK2.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Maika/ArcMK2.cs) (inherited `OpenEntry` decompression)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (16 bytes / 0x10):                                         |
|   0x00: signature = "BLD0" (4 bytes ASCII, uint32 LE 0x30444C42)  |
|   0x04: version (4 bytes, padded with 0x1A or NUL; "0"/"1"/"12"/"3")
|   0x08: count (int16 LE, 0 < count <= 32767)                      |
|   0x0A: index_offset (uint32 LE, offset to directory table)       |
|   0x0E: reserved (2 bytes, unused by reader; written as 0x0000)   |
+-------------------------------------------------------------------+
| Entry Payloads (starting at 0x10):                                |
|   Concatenated entry data blocks in directory order               |
+-------------------------------------------------------------------+
| Directory Index Table (at index_offset, count * 0x10 bytes):      |
|   Repeated count times:                                           |
|     +0x00: name (12 bytes / 0x0C, NUL-terminated CP932)           |
|     +0x0C: size (uint32 LE, stored entry size in bytes)           |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `signature` | Must equal `b"BLD0"` (`0x30444C42`). |
| `0x04` | `char[4]` | `version` | Version string trimmed at first NUL and trailing `0x1A` bytes. Valid values: `"0"`, `"1"`, `"12"`, `"3"`. |
| `0x08` | `int16 LE` | `count` | Number of entries in the archive. Must satisfy `0 < count <= 32767`. |
| `0x0A` | `uint32 LE` | `index_offset` | Absolute byte offset of the directory index table. |
| `0x0E` | `uint16 LE` | `reserved` | Unused padding (written as `0`). |

---

## Directory Entry Record

Each directory entry is fixed at `0x10` (`16`) bytes:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[12]` | `name` | Entry filename, NUL-terminated CP932 (Shift-JIS). |
| `0x0C` | `uint32 LE` | `size` | Stored size of the entry payload in bytes. |

Entry offsets are **not** stored in the index table. Instead, `data_offset` starts at `0x10` and advances by each entry's `size` sequentially:

```text
entry[0].offset = 0x10
entry[i].offset = entry[i - 1].offset + entry[i - 1].size
```

---

## Entry Compression (Inherited from `Mk2Opener`)

When reading an entry, if its stored length is at least 10 bytes and it begins with one of the 2-byte wrapper signatures `C1` (`0x3143`), `D1` (`0x3144`), `E1` (`0x3145`), or `F1` (`0x3146`):

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[2]` | `magic` | `"C1"`, `"D1"`, `"E1"`, or `"F1"`. |
| `0x02` | `uint32 LE` | `packed_size` | Length of the compressed payload starting at `+0x0A`. |
| `0x06` | `uint8[4]` | `reserved` | Skipped by the decoder. |
| `0x0A` | `uint8[packed_size]` | `payload` | LZSS-compressed stream (optionally scrambled for `E1`). |

If `14 <= packed_size <= entry.size - 10`:

1. **`E1` Byte-Swap Unscrambling**: Because `BldOpener` creates a plain `ArcFile` (not `MkArchive`), the inherited `Mk2Opener.OpenEntry` falls back to `DefaultScheme`:
   - `ScrambledSize = 14`
   - Swap byte `7` ↔ byte `11`
   - Swap byte `9` ↔ byte `12`
2. **LZSS Decompression**: Standard Okumura 1989 LZSS (`frame_size = 0x1000`, `frame_init_pos = 0xFEE`, `frame_fill = 0x00`).
3. **Optional BPR Post-Processing**: Check the first 5 bytes of the LZSS output:
   - `"BPR02"`: apply BPR decompression with `rle_code = 3` to the remaining bytes.
   - `"BPR01"`: apply BPR decompression with `rle_code = 1` to the remaining bytes.
   - Otherwise: return the full LZSS output as-is.

### BPR Stream Format

The BPR decoder reads chunks until EOF or control byte `0xFF`:

- `ctl` (`uint8`): control byte (`0xFF` = end of stream).
- `count` (`int32 LE`): output byte count for this chunk (must be `>= 0`).
- If `ctl == rle_code`: read 1 byte `b` and emit `b` repeated `count` times.
- Else: copy `count` literal bytes from the input stream.

---

## Creation (Write Support)

The native creator writes uncompressed `DAT/BLD` archives:

1. Validates `1 <= count <= 32767`.
2. Normalizes each filename (`\` → `/`, strips leading `/`), rejects empty/blank names or NUL characters, encodes as CP932, and requires length `<= 12` bytes.
3. Ensures `index_offset = 0x10 + sum(sizes)` fits within `uint32`.
4. Writes the 16-byte header (`b"BLD0"`, `b"0\x1a\x1a\x1a"`, `count`, `index_offset`, `0x0000`), concatenated raw entry payloads, and the `count * 16`-byte index table.

---

## Bounds, Validation & Upstream Caveats

- **Header/index bounds**: File size must be at least `0x10`; `0x10 <= index_offset < file_size` and `index_offset + count * 0x10 <= file_size`.
- **Entry overlap check**: Non-empty entry payloads must not extend past `file_size` or overlap `[index_offset, index_offset + count * 0x10)`.
- **Decompression bounds**: Both LZSS and BPR decompression enforce `DEFAULT_MAX_DECOMPRESS_SIZE` (256 MiB) and reject negative BPR counts or truncated streams with `CorruptArchiveError`.
- **Upstream `entry.Size - 10` underflow**: In `Mk2Opener.OpenEntry`, `packed_size > entry.Size - 10` is evaluated using unsigned arithmetic without first verifying `entry.Size >= 10`. GarEx explicitly checks `len(raw) >= 10` first.
- **No compression flag in index**: Because the index does not store a compression bit, an uncompressed entry whose raw bytes happen to start with `C1`/`D1`/`E1`/`F1` and satisfy `14 <= u32_le(raw[2:6]) <= len(raw) - 10` will be treated as compressed by the inherited `Mk2Opener.OpenEntry` logic.
