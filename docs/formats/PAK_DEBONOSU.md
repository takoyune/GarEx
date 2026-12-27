# Technical Format Specification: PAK/Debonosu

- **Format Tag**: `PAK/Debonosu` (Aliases: `DEBONOSU/PAK`, `DEBONOSU`)
- **Engine**: Debonosu Works
- **Primary Extension**: `.pak`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/Debonosu/ArcPAK.cs
- **Signature**: `b"PAK\x00"` (`0x004B4150` little-endian `uint32`)
- **Implementation**: `src/garex/backends/native/formats/pak_debonosu.py`

---

## 1. Overview

`PAK/Debonosu` is a hierarchical resource archive format used by Debonosu Works games. It stores a raw-deflate compressed directory tree followed by concatenated raw-deflate compressed file payloads.

---

## 2. Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

### Archive Header (minimum 12 bytes)

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[4]` | `magic` | Signature `PAK\x00` (`0x004B4150`) |
| `0x04` | `uint16` | `index_offset` | Offset to the index info block from start of archive (`>= 12`) |
| `0x06` | `uint32` | `reserved` | Unused / unknown field |
| `0x0A` | `uint16` | `reserved_zero` | Must be `0` |

---

### Index Info Block (at `index_offset`, minimum `0x14` bytes)

| Relative Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `+0x00` | `uint32` | `info_size` | Size of this info block in bytes (`>= 0x14`); compressed index begins at `index_offset + info_size` |
| `+0x04` | `uint32` | `unknown` | Unused / unknown field |
| `+0x08` | `int32` | `root_count` | Number of entries at the root directory level |
| `+0x0C` | `uint32` | `unpacked_size` | Uncompressed size of the serialized directory index |
| `+0x10` | `uint32` | `packed_size` | Compressed size of the raw deflate directory index |

The compressed index occupies `[index_offset + info_size, index_offset + info_size + packed_size)`.
File payload offsets in the index are relative to `base_offset = index_offset + info_size + packed_size`.

---

### Decompressed Directory Index Records

The index is a depth-first serialization of directory and file records. Each record begins with 52 (`0x34`) bytes of fixed metadata followed by a null-terminated CP932 (Shift-JIS) entry name:

| Relative Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `+0x00` | `int64` | `offset` | Byte offset relative to `base_offset` (files) |
| `+0x08` | `int64` | `unpacked` | Uncompressed byte size (files) or child entry count (directories) |
| `+0x10` | `int64` | `packed` | Compressed byte size (files) |
| `+0x18` | `uint32` | `flags` | Bit `0x10` marks a directory entry |
| `+0x1C` | `uint64` | `ctime` | Creation timestamp (unused) |
| `+0x24` | `uint64` | `atime` | Access timestamp (unused) |
| `+0x2C` | `uint64` | `mtime` | Modification timestamp (unused) |
| `+0x34` | `cstring` | `name` | Null-terminated CP932 filename or directory name |

When `flags & 0x10` is non-zero, `int(unpacked)` child records immediately follow in the stream and are prefixed with the directory name.

---

### Compression

Both the directory index and file payloads use **raw deflate** (RFC 1951, no zlib header or Adler-32 trailer; `wbits = -15` / `-zlib.MAX_WBITS`).

---

## 3. Structural Validation & Security

1. File length must be at least `12` bytes, bytes `0..4` must equal `b"PAK\x00"`, and `uint16` at offset `0x0A` must equal `0`.
2. `index_offset >= 12` and `index_offset + 0x14 <= file_length`.
3. `info_size >= 0x14`, `root_count >= 0` (`> 0` during `probe()`), `unpacked_size <= DEFAULT_MAX_DECOMPRESS_SIZE`, and `index_offset + info_size + packed_size <= file_length`.
4. All raw deflate streams are decompressed using bounded `zlib.decompressobj(-zlib.MAX_WBITS)` with `max_length` and `unconsumed_tail` checks to prevent decompression bombs.
5. Directory recursion depth, total entry count, filename length, and every file's `[base_offset + offset, base_offset + offset + packed)` span are strictly validated.
