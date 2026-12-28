# DxLib Archive Version 8 (BIN/DXLIB) Format Specification

## Overview

The `BIN/DXLIB` format represents **DxLib archive version 8** (`.bin`) container files as defined in GARbro's `Dx8Opener`.

- **Engine**: DxLib
- **Tag**: `BIN/DXLIB`
- **Aliases**: *(none — `aliases = ()`)*
- **Default Extensions**: `.bin`
- **Signature**: `0x00085844` (`b"DX\x08\x00"` little-endian)
- **Hierarchical**: Yes (`is_hierarchic = True`)
- **Read/Write**: Read-only stub (`can_write = False`)
- **Upstream Reference**: [GARbro ArcDX8.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/DxLib/ArcDX8.cs)

> **Upstream Status:** GARbro's `ArcDX8.cs` is an incomplete stub. `Dx8Opener.TryOpen` parses the `0x2C`-byte header, validates `DirTable < IndexSize` and `FileTable < IndexSize`, reads the index buffer at `IndexOffset`, applies first-stage repeating-key XOR decryption using `DefaultKey`, and then stops at the comments `// decrypt-2` and `// decompress`, returning `null`.

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (0x2C / 44 bytes):                                         |
|   0x00: signature    = 0x00085844 (uint32 LE, "DX\x08\x00")       |
|   0x04: index_size   (uint32 LE)                                  |
|   0x08: base_offset  (int64 LE)                                   |
|   0x10: index_offset (int64 LE)                                   |
|   0x18: file_table   (int64 LE, cast to uint32 in upstream)       |
|   0x20: dir_table    (int64 LE, cast to uint32 in upstream)       |
|   0x28: code_page    (int32 LE)                                   |
+-------------------------------------------------------------------+
| Archive Body & Index Region:                                      |
|   Index table of length index_size bytes located at index_offset. |
|   Stage-1 XOR decryption uses the 7-byte DefaultKey.              |
|   Stage-2 decryption, decompression, and entry decoding are not   |
|   implemented in the upstream reference.                          |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `uint32 LE` | `signature` | Must equal `0x00085844` (`b"DX\x08\x00"`). |
| `0x04` | `uint32 LE` | `index_size` | Size in bytes of the encrypted/compressed index region. |
| `0x08` | `int64 LE` | `base_offset` | Base byte offset for archive payload data. |
| `0x10` | `int64 LE` | `index_offset` | Byte offset from start of file to the index region. |
| `0x18` | `int64 LE` | `file_table` | Offset of the file table within the index region. |
| `0x20` | `int64 LE` | `dir_table` | Offset of the directory table within the index region. |
| `0x28` | `int32 LE` | `code_page` | Character encoding code page identifier. |

---

## Validation Rules

GarEx validates the following invariants before reading the index region and raises `CorruptArchiveError` on failure:

1. `file_size >= 0x2C` (full header present).
2. `signature == 0x00085844`.
3. `index_size > 0`.
4. `0x2C <= base_offset <= file_size`.
5. `0x2C <= index_offset <= file_size` and `index_size <= file_size - index_offset`.
6. `0 <= file_table < index_size`.
7. `0 <= dir_table < index_size`.

---

## Stage-1 Index Decryption

The index region (`file[index_offset : index_offset + index_size]`) is XOR-decrypted byte-by-byte starting at key position `0` using the 7-byte repeating `DefaultKey`:

```text
DefaultKey = [0xBE, 0xC8, 0x8A, 0xF5, 0x28, 0x50, 0xC9]
out[i] = data[i] ^ DefaultKey[i % 7]
```

After stage-1 decryption, upstream `ArcDX8.cs` contains only:

```csharp
// decrypt-2
// decompress
return null;
```

Because stage-2 decryption, index decompression, and directory/file record parsing are absent in the upstream source, GarEx does not fabricate those stages. Calling `list_entries` on a structurally valid header performs validation, caches the parsed header and stage-1 decrypted index on `reader.cache`, and raises `UnsupportedFormatError`. Calling `read_entry` also raises `UnsupportedFormatError`.
