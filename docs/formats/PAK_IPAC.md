# Technical Format Specification: PAK/IPAC

- **Format Tag**: `PAK/IPAC` (Aliases: `IPAC`)
- **Engine**: BaseUnit (IPAC)
- **Primary Extension**: `.pak`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/Ipac/ArcIPAC.cs
- **Signature**: `b"IPAC"` (`0x43415049` little-endian `uint32`)
- **Implementation**: `src/garex/backends/native/formats/pak_ipac.py`

---

## 1. Overview

`PAK/IPAC` is a flat (non-hierarchical) resource archive format used by BaseUnit games. It consists of an 8-byte header followed by a fixed-size directory table of `0x2C`-byte entries and raw or `IEL1` LZSS-compressed payloads.

---

## 2. Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

### Archive Header (8 bytes)

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[4]` | `magic` | ASCII signature `IPAC` (`0x43415049`) |
| `0x04` | `int16` | `count` | Number of entries in the directory table (`> 0`) |
| `0x06` | `uint16` | `reserved` | Unused / reserved |

---

### Directory Table (starting at offset `0x08`)

The directory contains `count` consecutive records of `0x2C` (44) bytes each, spanning `[0x08, 0x08 + count * 0x2C)`.

| Relative Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `+0x00` | `char[0x20]` | `name` | Null-terminated CP932 (Shift-JIS) filename (max 32 bytes) |
| `+0x20` | `uint32` | `reserved` | Unused / unknown field |
| `+0x24` | `uint32` | `offset` | Absolute byte offset of entry payload from start of archive |
| `+0x28` | `uint32` | `size` | Stored byte size of entry payload (including `IEL1` header if packed) |

---

### Entry Payload & Compression

Each entry payload is either stored verbatim or wrapped in an `IEL1` LZSS container:

| Relative Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `+0x00` | `char[4]` | `pack_magic` | ASCII signature `IEL1` when compressed |
| `+0x04` | `uint32` | `unpacked_size` | Expected uncompressed payload length in bytes |
| `+0x08` | `uint8[size - 8]` | `lzss_data` | Okumura 1989 LZSS stream (`frame_size = 0x1000`, `frame_init_pos = 0xFEE`, `frame_fill = 0x00`) |

If the payload begins with `IEL1`:
* A stored size `< 8` bytes is invalid (truncated header) and rejected as corrupt.
* The remaining `size - 8` bytes are decompressed using Okumura 1989 LZSS with strict output bounds capped at `unpacked_size`.

Otherwise, the `size` bytes at `offset` are returned verbatim.

---

## 3. Structural Validation & Probing

1. File length must be at least `8` bytes.
2. Bytes `0..4` must equal `b"IPAC"`.
3. `count` (`int16` at offset `4`) must be strictly positive (`1..32767`).
4. The directory table end `8 + count * 0x2C` must not exceed file length.
5. Every entry must satisfy `index_end <= offset <= file_length` and `offset + size <= file_length`.
6. Any entry beginning with `b"IEL1"` must have `size >= 8`, and LZSS decompression is strictly bounded.
