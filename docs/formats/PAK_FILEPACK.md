# Technical Format Specification: PAK/FilePack

- **Format Tag**: `PAK/FilePack` (Aliases: `PALETTE/PAK`, `FILEPACK`)
- **Engine**: Palette
- **Primary Extension**: `.pak`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/Palette/ArcPAK.cs
- **Signature**: `b"FilePack"` (`uint32` `0x656C6946` followed by ASCII `b"Pack"`)
- **Implementation**: `src/garex/backends/native/formats/pak_filepack.py`
- **Write Support**: Enabled in GarEx (`can_write = True`)

---

## 1. Overview

`PAK/FilePack` is a flat (non-hierarchical), uncompressed resource archive format used by Palette titles. It stores a 12-byte header followed by a fixed-size directory table whose filenames are obfuscated with a byte-wise `XOR 0xFF` mask, followed by verbatim entry payloads (commonly `PGA`, `CHR/Palette`, `OGG`, and `WAV` resources).

---

## 2. Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

### Archive Header (12 bytes)

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `char[8]` | `magic` | ASCII signature `FilePack` (`0x656C6946` + `0x6B636150`) |
| `0x08` | `int32` | `count` | Number of entries in the directory table (`1 <= count < 0x40000`) |

---

### Directory Table (starting at offset `0x0C`)

The directory contains `count` consecutive records of `0x28` (40) bytes each, spanning `[0x0C, 0x0C + count * 0x28)`.

| Relative Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `+0x00` | `uint8[0x20]` | `name` | Entry filename XORed byte-for-byte with `0xFF`; after unmasking, a null-terminated CP932 (Shift-JIS) string (max 32 bytes) |
| `+0x20` | `uint32` | `size` | Uncompressed payload length in bytes |
| `+0x24` | `uint32` | `offset` | Absolute byte offset of entry payload from start of archive |

Note that `size` precedes `offset` in each directory record.

---

### Entry Payload

Entry payloads are stored verbatim without compression or encryption at `offset` with length `size`.

---

## 3. Structural Validation & Probing

1. File length must be at least `0x0C` (12) bytes.
2. Bytes `0x00..0x08` must equal `b"FilePack"`.
3. `count` (`int32` at `0x08`) must satisfy `1 <= count < 0x40000`.
4. The directory end `index_end = 0x0C + count * 0x28` must not exceed file length.
5. For every entry:
   - Unmasking the 32-byte name field with `XOR 0xFF` and trimming at the first NUL byte must yield a non-empty filename.
   - `index_end <= offset <= file_length` and `size <= file_length - offset`.

---

## 4. Archive Creation (GarEx Extension)

When creating a `PAK/FilePack` archive:

1. Because the format is flat, each entry uses the input file's basename (`Path(rel_path).name`).
2. Filenames are encoded as CP932, must be non-empty and at most 32 bytes, padded with `0x00` to 32 bytes, and then XORed byte-for-byte with `0xFF`.
3. Entry count must satisfy `1 <= count < 0x40000`, and all payload offsets and sizes must fit within unsigned 32-bit bounds.
4. Payloads are written sequentially immediately after the directory table at `offset = 0x0C + count * 0x28`.
