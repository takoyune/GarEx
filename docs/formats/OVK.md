# RealLive Audio Archive (`OVK` / `NWK`) Specification

## Overview

The `OVK` format is the headerless audio archive container used by the **RealLive** engine to pack voice clips and sound effects. It appears in two variants distinguished by file extension:

- `.ovk`: stores Ogg Vorbis audio entries (`*.ogg`) with 16-byte (`0x10`) index records.
- `.nwk`: stores RealLive NWA audio entries (`*.nwa`) with 12-byte (`0x0C`) index records.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/RealLive/ArcOVK.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/RealLive/ArcOVK.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (4 bytes at 0x00):                                   |
| - Entry Count (int32 LE)                                    |
+-------------------------------------------------------------+
| Index Table (count * entry_size bytes at 0x04):             |
|   .ovk: entry_size = 0x10 (16 bytes)                        |
|   .nwk: entry_size = 0x0C (12 bytes)                        |
|                                                             |
|   Per Entry:                                                |
|   - Size (uint32 LE)                                        |
|   - Offset (uint32 LE)                                      |
|   - ID (uint32 LE)                                          |
|   - Reserved / Unused (uint32 LE, .ovk only)                |
+-------------------------------------------------------------+
| Raw Audio Payloads (starting at >= 4 + count * entry_size)  |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `int32` | Number of audio entries (`count`). Must satisfy `0 < count < 0x40000`. |

---

## Index Entry Layout

### `.ovk` Variant (`entry_size = 0x10`, entry extension `.ogg`)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Payload size in bytes. |
| `0x04` | 4 | `uint32` | Absolute payload offset in archive. |
| `0x08` | 4 | `uint32` | Numeric clip identifier (`id`). |
| `0x0C` | 4 | `uint32` | Reserved / padding (ignored during extraction). |

### `.nwk` Variant (`entry_size = 0x0C`, entry extension `.nwa`)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `uint32` | Payload size in bytes. |
| `0x04` | 4 | `uint32` | Absolute payload offset in archive. |
| `0x08` | 4 | `uint32` | Numeric clip identifier (`id`). |

---

## Entry Naming & Type

Entries have no stored filenames. Each entry name is synthesized from the archive base filename (without extension), the entry's numeric `id` zero-padded to 5 digits, and the variant extension:

```
{base_name}#{id:05d}.{entry_ext}
```

Examples:
- `z0001.ovk` with `id = 7` → `z0001#00007.ogg`
- `voice02.nwk` with `id = 123` → `voice02#00123.nwa`

All entries are uncompressed raw slices with `type = "audio"` and `packed_size = None`.

---

## Validation Rules

Because `OVK`/`NWK` has no magic signature, strict validation is required during probing and parsing:

1. Archive filename extension must be `.ovk` or `.nwk` (case-insensitive).
2. `file_size >= 4` and `0 < count < 0x40000`.
3. `data_offset = 4 + count * entry_size` must satisfy `data_offset < file_size`.
4. For every entry:
   - `offset >= data_offset`
   - `offset + size <= file_size`
