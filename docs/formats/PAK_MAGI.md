# Technical Format Specification: PAK/MAGI

- **Format Tag**: `PAK/MAGI` (Aliases: `MAGI/PAK`)
- **Engine**: MAGI / NitroPlus (unencrypted variant of NitroPlus PakOpener v3/v4)
- **Primary Extension**: `.pak`
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/NitroPlus/ArcPAK.cs
- **Signatures**: `0x00000003` (`3`), `0x00000004` (`4`)
- **Implementation**: `src/garex/backends/native/formats/magi_pak.py`

---

## 1. Overview

`PAK/MAGI` is an unencrypted archive format used by MAGI games. Its structure closely resembles NitroPlus `PakOpener` v3/v4, storing a zlib-compressed directory index immediately after a fixed `0x118`-byte header followed by raw or zlib-compressed file payloads.

Version `3` stores flat/inline entry names. Version `4` adds directory records that update the active directory prefix (`cur_dir`) for subsequent file entries.

---

## 2. Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

### Archive Header (`0x118` bytes)

| Offset | Type | Field Name | Description |
| :--- | :--- | :--- | :--- |
| `0x00` | `int32` | `version` | Archive format version (`3` or `4`) |
| `0x04` | `int32` | `count` | Total number of index records (includes directory records in v4) |
| `0x08` | `uint32` | `reserved` | Unused by reader |
| `0x0C` | `uint32` | `index_size` | Byte length of the zlib-compressed index stream at `0x118` |
| `0x10` | `uint8[0x108]` | `padding` | Reserved / header padding |

* **Compressed Index Offset**: `0x118`
* **Payload Base Offset (`base_offset`)**: `0x118 + index_size`

---

### Decompressed Index Stream

The `index_size` bytes starting at `0x118` are compressed with **zlib** (RFC 1950). Once decompressed, the stream contains `count` sequential records.

#### Common Record Prefix

| Type | Field Name | Description |
| :--- | :--- | :--- |
| `int32` | `name_length` | Byte length of the following name buffer (must be `> 0`) |
| `char[name_length]` | `name` | Null-terminated C-string (CP932 / Shift-JIS) |

#### Version 4 Directory Flag

When `version > 3`, each record includes a `int32 is_dir` field immediately after `name`:

* If `is_dir != 0`: the record is a directory entry.
  * Sets `cur_dir = name`.
  * Followed by `20` skipped bytes (`int64`, `int32`, `int64`).
  * No file entry is emitted.
* If `is_dir == 0`: the record is a file entry.
  * If `cur_dir` is non-empty, `name` is combined with `cur_dir` (`cur_dir/name`).

#### File Entry Metadata (`20` bytes)

| Type | Field Name | Description |
| :--- | :--- | :--- |
| `uint32` | `rel_offset` | Payload offset relative to `base_offset` (`offset = base_offset + rel_offset`) |
| `uint32` | `unpacked_size` | Uncompressed payload size in bytes |
| `uint32` | `reserved` | Unused / unknown metadata |
| `uint32` | `is_packed` | Non-zero if entry may be zlib-compressed |
| `uint32` | `packed_size` | Compressed payload size in bytes |

An entry is treated as zlib-compressed if and only if `is_packed != 0` **and** `packed_size != 0`:
* If packed: stored size on disk is `packed_size`, decompressed on read using bounded zlib decompression.
* If not packed: stored size on disk is `unpacked_size`, read verbatim.

---

## 3. Structural Validation & Probing

1. File length must be at least `0x118 + 2` bytes.
2. `version` must be `3` or `4`.
3. `0 < count <= 500,000`.
4. `index_size >= 2` and `0x118 + index_size <= file_length`.
5. The two bytes at offset `0x118` must form a valid RFC 1950 zlib header (`(cmf & 0x0F) == 8`, `(cmf >> 4) <= 7`, `((cmf << 8) | flg) % 31 == 0`).
6. Every file record must satisfy `base_offset <= offset <= file_length` and `offset + stored_size <= file_length`.
7. Zlib decompression of both the index stream and packed entries is strictly bounded to prevent decompression bombs.
