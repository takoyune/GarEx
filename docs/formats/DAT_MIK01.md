# MAIKA DAT/MIK01 Format Specification

## Overview

The `DAT/MIK01` format is a flat resource archive used by **MAIKA** visual novel engines. It supports two header signatures (`MIK01` and `USG01`), stores entry payloads sequentially immediately after a 16-byte header, and places a fixed-stride 16-byte directory table at the end (or arbitrary offset) of the archive. Individual entry payloads may be raw or wrapped in a 10-byte container containing Okumura LZSS compression, optional prefix byte-swapping (for `E1` streams), and an optional second-stage `BPR01`/`BPR02` RLE stream.

- **Developer / Engine**: MAIKA
- **Tag**: `DAT/MIK01`
- **Aliases**: *(none)*
- **Default Extension**: `.dat`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcMIK01.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Maika/ArcMIK01.cs) (inherits archive opening and entry decompression from [GARbro ArcMK2.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Maika/ArcMK2.cs))

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (16 bytes / 0x10):                                         |
|   0x00: magic = "MIK0" or "USG0" (4 bytes ASCII)                  |
|   0x04: version/trailer = "1\x1A\x00" (3 bytes)                   |
|   0x07: reserved (1 byte, written as 0x00)                        |
|   0x08: count (int16 LE, 0 < count <= 0x7FFF)                     |
|   0x0A: index_offset (uint32 LE, absolute offset to directory)    |
|   0x0E: reserved (uint16 LE, written as 0x0000)                   |
+-------------------------------------------------------------------+
| Entry Payloads (starting at 0x10, sequential):                    |
|   Stored back-to-back in directory order                          |
+-------------------------------------------------------------------+
| Directory Index Table (at index_offset, count * 0x10 bytes):      |
|   Repeated count times:                                           |
|     +0x00: name (12 bytes / 0x0C, null-terminated CP932/Shift-JIS)|
|     +0x0C: size (uint32 LE, stored entry size in bytes)           |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | `b"MIK0"` (`0x304B494D` LE) or `b"USG0"` (`0x30475355` LE). |
| `0x04` | `uint8[3]` | `trailer` | Must equal `b"1\x1A\x00"`. Together with `magic`, forms `MIK01\x1A\x00` or `USG01\x1A\x00`. |
| `0x07` | `uint8` | `reserved0` | Unused by the reader; written as `0`. |
| `0x08` | `int16 LE` | `count` | Number of directory entries. Must satisfy `0 < count <= 32767`. |
| `0x0A` | `uint32 LE` | `index_offset` | Absolute byte offset of the directory index table. |
| `0x0E` | `uint16 LE` | `reserved1` | Unused by the reader; written as `0`. |

---

## Directory Entry Record

Each directory entry is fixed at `0x10` (`16`) bytes:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[12]` | `name` | Null-terminated CP932 (Shift-JIS) filename. Truncated at the first `0x00` byte. |
| `0x0C` | `uint32 LE` | `size` | Stored size of the entry payload in bytes. |

Entry payload offsets are not stored in the index; they are computed cumulatively starting at `offset = 0x10`:

```text
entry[0].offset = 0x10
entry[i].offset = entry[i - 1].offset + entry[i - 1].size
```

---

## Entry Compression & Scrambling

Inherited from `Mk2Opener.OpenEntry`:

1. If `entry.size < 10`, the entry is returned raw.
2. Read the first 2 bytes as `signature` (`uint16 LE`). If it is not one of:
   - `0x3143` (`"C1"`)
   - `0x3144` (`"D1"`)
   - `0x3145` (`"E1"`)
   - `0x3146` (`"F1"`)
   then the entry is returned raw.
3. Read `packed_size` (`uint32 LE`) at `entry.offset + 2`. Bytes `+6..+9` are skipped by upstream.
4. Select the scramble scheme from the 5-byte archive ID at header offset `0x00`:
   - `MIK01` (default scheme): `scrambled_size = 14`, swap pairs `(7, 11)` and `(9, 12)`.
   - `USG01` (`AR` scheme): `scrambled_size = 15`, swap pairs `(7, 13)` and `(9, 14)`.
5. If `packed_size < scrambled_size` or `packed_size > entry.size - 10`, the entry is returned raw.
6. Read `packed_size` bytes starting at `entry.offset + 10`.
7. If `signature == 0x3145` (`"E1"`), swap the byte pairs specified by the scramble scheme within the leading `scrambled_size` bytes.
8. Decompress with Okumura 1989 **LZSS** (`frame_size = 0x1000`, `frame_init_pos = 0xFEE`, `frame_fill = 0x00`).
9. Check the first 5 bytes of the LZSS output:
   - If `"BPR02"`, apply **BPR RLE decompression** to the remaining bytes with `rle_code = 3`.
   - If `"BPR01"`, apply **BPR RLE decompression** to the remaining bytes with `rle_code = 1`.
   - Otherwise, return the LZSS output directly.

### BPR RLE Stream

Repeating packets until EOF or `ctl == 0xFF`:

| Field | Type | Description |
| --- | --- | --- |
| `ctl` | `uint8` | Packet type: `0xFF` terminates; `ctl == rle_code` denotes an RLE run; any other value denotes literal bytes. |
| `count` | `int32 LE` | Number of output bytes to emit. |
| `payload` | `uint8` or `uint8[count]` | For RLE packets, 1 byte repeated `count` times; for literal packets, `count` raw bytes. |

---

## Creation (Write Support)

The native creator writes uncompressed `MIK01` archives:

1. Validates entry count (`1 <= count <= 32767`).
2. Normalizes each path to its basename (`\` → `/`, keeps final component if needed or strips leading `/`), rejects empty names or NUL bytes, encodes as CP932, and ensures it fits within 12 bytes.
3. Ensures total payload size plus header fits within `uint32` (`index_offset <= 0xFFFFFFFF`).
4. Writes the 16-byte header (`MIK01\x1A\x00\x00`, `count`, `index_offset`, `0`).
5. Writes all raw entry payloads sequentially starting at `0x10`.
6. Writes the directory index table at `index_offset` with 12-byte null-padded CP932 names and `uint32 LE` sizes.

---

## Bounds & Upstream Caveats

- File size must be at least `0x10` bytes for the header.
- `index_offset` must satisfy `0x10 <= index_offset <= file_size` and `index_offset + count * 0x10 <= file_size`.
- Every entry must satisfy `offset + size <= file_size`.
- LZSS and BPR decompression enforce strict upper output bounds (`DEFAULT_MAX_DECOMPRESS_SIZE`).
- **Upstream notes**:
  - `ArcMIK01.cs` does not explicitly guard `index_offset` bounds before reading index records.
  - `ArcMK2.cs` evaluates `entry.Size - 10` without first checking `entry.Size >= 10` (uint underflow on tiny entries).
  - `ArcMK2.cs` notes that scrambling may only apply to `'E1'` signatures.
  - `ArcMK2.cs` `BprDecompressor` does not reject negative packet counts or bound output size.
