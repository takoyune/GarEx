# Technical Format Specification: IFL

- **Format Tag**: `IFL` (Alias: `SILKY/IFL`)
- **Engine**: Silky's
- **Primary Extension**: `.ifl`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ArcIFL.cs
- **Signature**: `0x534C4649` (`"IFLS"`)
- **Implementation**: `src/garex/backends/native/formats/silky_ifl.py`

---

## 1. Overview

`IFL` is a flat (non-hierarchical) resource archive format used by Silky's engine games. An archive starts with a 12-byte header containing the `"IFLS"` signature, data offset, and entry count, followed by a contiguous directory table of fixed 24-byte entries. Individual entries may be stored raw or wrapped in a 12-byte `"CMP_"` header containing an Okumura 1989 LZSS stream (initialized with ring buffer fill byte `0x20`). Entries with the `.grd` extension are never unpacked by the archive layer so that image decoders can handle them directly.

---

## 2. Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

### Archive Header (12 bytes)

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[4]` | `magic` | ASCII signature `"IFLS"` (`0x534C4649`) |
| `0x04` | `uint32` | `data_offset` | Byte offset where entry payload data begins |
| `0x08` | `int32` | `count` | Number of entries in the directory table |

### Index Entry (`0x18` / 24 bytes each, starting at offset `0x0C`)

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[0x10]` | `name` | Null-terminated filename (CP932 / Shift-JIS) |
| `0x10` | `uint32` | `offset` | Absolute byte offset of entry payload |
| `0x14` | `uint32` | `size` | Stored payload size in bytes |

### Optional Compressed Entry Wrapper (`CMP_`)

When an entry satisfies all of the following conditions:
- `size > 12`
- filename does **not** end with `.grd` (case-insensitive)
- first 4 bytes at `offset` equal ASCII `"CMP_"`

its payload has the following layout:

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[4]` | `magic` | ASCII signature `"CMP_"` |
| `0x04` | `uint32` | `unpacked_size` | Uncompressed output length in bytes |
| `0x08` | `uint32` | `reserved` | Skipped by decoder |
| `0x0C` | `uint8[size - 12]` | `lzss_data` | Okumura 1989 LZSS stream (`frame_size=0x1000`, `frame_init_pos=0xFEE`, `frame_fill=0x20`) |

---

## 3. Structural Validation & Security Bounds

1. Header must be at least 12 bytes and start with exact bytes `"IFLS"`.
2. `0 < count <= 0x40000` (262,144 entries).
3. `12 < data_offset < file_size` and `12 + count * 0x18 <= data_offset`.
4. Every entry filename must be non-empty after trimming at the first null byte.
5. Every entry must satisfy `offset <= file_size` and `offset + size <= file_size`.
6. For `"CMP_"`-compressed entries, `unpacked_size` must not exceed `DEFAULT_MAX_DECOMPRESS_SIZE` (256 MiB).
