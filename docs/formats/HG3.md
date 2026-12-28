# Technical Format Specification: CatSystem2 HG3

- **Format Tag**: `HG3`
- **Engine**: CatSystem2
- **Primary Extension**: `.hg3`
- **Kind**: Archive (multi-image container)
- **Can Write**: No (read-only)
- **Upstream Source**: https://github.com/morkt/GARbro/blob/master/ArcFormats/CatSystem/ArcHG3.cs
- **Signature**: `0x332D4748` (`HG-3`)

---

## 1. Archive Structure Overview

A CatSystem2 `.hg3` multi-image container consists of:

1. **Header** (`0x00..0x0B`, 12 bytes):
   - `0x00..0x03`: Magic signature `48 47 2D 33` (`HG-3`, uint32 LE `0x332D4748`).
   - `0x04..0x0B`: Container header bytes (8 bytes); entry scanning begins at offset `0x0C`.
2. **Sequential Image Sections** (starting at offset `0x0C`):
   - One or more contiguous sections, each beginning with an 8-byte prefix followed by a `stdinfo` chunk and image chunk data.

---

## 2. Section Header Layout

Scanning starts at `offset = 0x0C` with section index `i = 0`, repeating while `offset + 0x14 < file_size` and the bytes at `offset + 0x08` match ASCII `"stdinfo"`:

| Offset from Section Start | Type | Description | Size |
|---|---|---|---|
| `0x00` | `uint32` | `section_size` (LE). If `0`, treated as `file_size - offset` (extends to EOF). | 4 bytes |
| `0x04` | `byte[4]` | Reserved / section prefix bytes. | 4 bytes |
| `0x08` | `byte[7]` | ASCII tag `"stdinfo"` (followed by 1 byte padding/null). | 7 bytes |
| `0x10` | `uint32` | `stdinfo_size` (LE), relative to `offset + 0x08`. | 4 bytes |

Following the `stdinfo` block at `offset + 0x08 + stdinfo_size`:
- If the bytes match ASCII `"img"`, an entry is registered:
  - **Name**: `"{base_name}#{i:04d}"` (where `base_name` is the archive filename without extension)
  - **Type**: `"image"`
  - **Offset**: `offset + 0x08`
  - **Size**: `section_size - 0x08`

The scanner advances by `offset += section_size` and increments `i += 1`. At least one valid image entry must be present.

---

## 3. Extraction & Bounds Validation Rules

1. Verify the file begins with `b"HG-3"`.
2. For each section starting at `0x0C`:
   - If `section_size == 0`, set `section_size = file_size - offset`.
   - Reject `section_size < 8` or `offset + section_size > file_size`.
   - Reject `8 + stdinfo_size > section_size` or `offset + 8 + stdinfo_size + 3 > file_size`.
   - Register the entry if bytes at `offset + 8 + stdinfo_size` equal `b"img"`.
3. Reject archives with zero registered entries.
4. When reading an entry, validate `0 <= entry.offset`, `0 <= entry.size`, and `entry.offset + entry.size <= file_size`, then return the raw slice `[entry.offset : entry.offset + entry.size]`.
