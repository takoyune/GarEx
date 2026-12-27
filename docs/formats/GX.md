# Scoop GX Format Specification

## Overview

The `GX` format is a flat resource archive used by **Scoop** games (`.gx`, `.fx`, `.vx` files). It consists of a 16-byte header starting with the ASCII magic `PARROT1.0`, a fixed-stride directory table of 18-byte entry records, a null-terminated CP932 string table, and raw or zlib-compressed entry payloads.

- **Developer / Engine**: Scoop
- **Tag**: `GX`
- **Aliases**: `SCOOP/GX`
- **Extensions**: `.gx`, `.fx`, `.vx`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcGX.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Scoop/ArcGX.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (16 bytes / 0x10):                                         |
|   0x00: magic = "PARROT1.0" (9 bytes ASCII)                       |
|   0x09: pad (1 byte, typically 0x00)                              |
|   0x0A: count (int16 LE, 0 < count <= 0x7FFF)                     |
|   0x0C: index_size (uint32 LE, end offset of index + name table)  |
+-------------------------------------------------------------------+
| Directory Entry Table (starting at 0x10, count * 0x12 bytes):     |
|   Repeated count times:                                           |
|     +0x00: compression (uint16 LE; > 1 means zlib-compressed)     |
|     +0x02: name_offset (uint32 LE, absolute offset from 0x00)     |
|     +0x06: offset (uint32 LE, absolute payload offset from 0x00)  |
|     +0x0A: size (uint32 LE, stored/compressed size in bytes)      |
|     +0x0E: unpacked_size (uint32 LE, uncompressed size in bytes)  |
+-------------------------------------------------------------------+
| Name Table (0x10 + count * 0x12 .. index_size):                   |
|   Null-terminated CP932 filenames                                 |
+-------------------------------------------------------------------+
| Entry Payloads (starting at index_size):                          |
|   Raw bytes (compression <= 1) or zlib stream (compression > 1)   |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[9]` | `magic` | Must equal `b"PARROT1.0"`. |
| `0x09` | `uint8` | `pad` | Padding byte (written as `0x00`). |
| `0x0A` | `int16 LE` | `count` | Number of directory entries. Must satisfy `0 < count <= 32767`. |
| `0x0C` | `uint32 LE` | `index_size` | Total byte length of header + directory table + name table from offset `0x00`. |

---

## Directory Entry Record

Each directory entry is fixed at `0x12` (`18`) bytes (`<HIIII`):

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `uint16 LE` | `compression` | Compression flag. Values `> 1` indicate zlib compression; `0` or `1` indicate uncompressed raw data. |
| `0x02` | `uint32 LE` | `name_offset` | Absolute offset from `0x00` to the null-terminated CP932 entry name within `[table_end, index_size)`. |
| `0x06` | `uint32 LE` | `offset` | Absolute byte offset of the entry payload from `0x00`. |
| `0x0A` | `uint32 LE` | `size` | Stored (compressed) payload size in bytes. |
| `0x0E` | `uint32 LE` | `unpacked_size` | Uncompressed payload size in bytes. |

---

## Compression

- When `compression <= 1`: payload bytes are stored verbatim.
- When `compression > 1`: payload bytes are a standard zlib stream, decompressed via `safe_zlib_decompress` with an upper bound matching `unpacked_size` (capped at `DEFAULT_MAX_DECOMPRESS_SIZE`).
- After decompression, the output length must match `unpacked_size`; any mismatch raises `CorruptArchiveError`.
- Entry compression flags and sizes are cached per `BinaryReader` instance in `reader.cache` so that even packed entries whose compressed length equals their unpacked length are decompressed accurately.

---

## Creation (Write Support)

The native creator writes standard `PARROT1.0` archives:

1. Validates entry count (`1 <= count <= 32767`).
2. Normalizes each path (`\` → `/`, strips leading `/`), rejects empty/blank names or NUL bytes, and encodes filenames in CP932.
3. Compresses non-empty payloads with `zlib.compress`; stores the compressed bytes with `compression = 2` when strictly smaller than the raw payload, otherwise stores raw bytes with `compression = 0`.
4. Writes the 16-byte header, 18-byte directory records, null-terminated name table, and payloads while enforcing `uint32` offset/size bounds.

---

## Bounds & Validation

- File size must be at least `16` bytes (`0x10`) for the header.
- `magic` must equal `b"PARROT1.0"`.
- `count` must satisfy `0 < count <= 0x7FFF`.
- `table_end <= index_size <= file_size`, where `table_end = 0x10 + count * 0x12`.
- Every entry's `name_offset` must satisfy `table_end <= name_offset < index_size`, decode as valid CP932, and be non-empty / non-whitespace.
- Every entry must satisfy `offset >= 0`, `size >= 0`, `offset <= file_size`, `size <= file_size - offset`, and for non-empty entries `offset >= index_size`.
- Packed entries must have `unpacked_size <= DEFAULT_MAX_DECOMPRESS_SIZE` and match the declared `unpacked_size` after zlib decompression.
- Any violation raises `CorruptArchiveError`.
