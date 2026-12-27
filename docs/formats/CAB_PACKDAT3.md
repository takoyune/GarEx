# EntExec CAB/PackDat3 Format Specification

## Overview

The `CAB/PackDat3` format is a flat (non-hierarchical) resource archive used by **Entertainment Executive Engine (EntExec)** games (`.cab` files). It consists of a 12-byte header, a fixed-stride directory table of 268-byte (`0x10C`) entries, and contiguous raw entry payloads.

- **Developer / Engine**: Entertainment Executive Engine (EntExec)
- **Tag**: `CAB/PackDat3`
- **Aliases**: *(none)*
- **Default Extension**: `.cab`
- **Hierarchical**: No (`IsHierarchic = false`)
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcCAB.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/EntExec/ArcCAB.cs)

---

## Binary Layout

All multi-byte integers are encoded in **Little-Endian (LE)**.

```text
+-------------------------------------------------------------------+
| Header (12 bytes / 0x0C):                                         |
|   0x00: signature = "Pack" (uint32 LE = 0x6B636150)               |
|   0x04: magic = "Dat3" (4 bytes ASCII)                            |
|   0x08: count (int32 LE, 0 < count < 0x40000)                     |
+-------------------------------------------------------------------+
| Directory Index Table (starting at 0x0C, count * 0x10C bytes):    |
|   Repeated count times:                                           |
|     +0x000: name (0x100 / 256 bytes, null-terminated CP932)       |
|     +0x100: offset (uint32 LE, absolute offset from file start)   |
|     +0x104: size (uint32 LE, stored payload size in bytes)        |
|     +0x108: unpacked_size (uint32 LE, declared unpacked size)     |
+-------------------------------------------------------------------+
| Entry Payloads:                                                   |
|   Raw byte slices referenced by [offset, offset + size)           |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `uint32 LE` | `signature` | Must equal `0x6B636150` (`b"Pack"`). |
| `0x04` | `char[4]` | `magic` | Must equal `b"Dat3"`. |
| `0x08` | `int32 LE` | `count` | Number of directory entries. Must satisfy `0 < count < 0x40000` (262,144). |

---

## Directory Entry Record

Each directory entry is fixed at `0x10C` (`268`) bytes:

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x000` | `uint8[0x100]` | `name` | Null-terminated filename encoded in CP932 (Shift-JIS), padded with zeroes to 256 bytes. Must be non-empty. |
| `0x100` | `uint32 LE` | `offset` | Absolute byte offset of the entry payload from the start of the archive. |
| `0x104` | `uint32 LE` | `size` | Stored payload size in bytes. |
| `0x108` | `uint32 LE` | `unpacked_size` | Declared unpacked payload size in bytes. |

---

## Compression & Encryption

- **Encryption**: None. Both the directory table and entry payloads are stored unencrypted.
- **Compression**: None handled by upstream `CabOpener`. Although each directory record includes an `unpacked_size` field and upstream constructs `PackedEntry` instances, `CabOpener` does not override `OpenEntry` and never sets `IsPacked`; reading an entry returns the raw `size` bytes starting at `offset`.

---

## Upstream Caveats

1. **`unpacked_size` is informational only**: In [ArcCAB.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/EntExec/ArcCAB.cs), `CabOpener` reads `UnpackedSize` into a `PackedEntry` without overriding `OpenEntry` or invoking any decompressor. When `unpacked_size != size` and `unpacked_size > 0`, the GarEx native decoder preserves `size = unpacked_size` and `packed_size = size` in the returned `Entry` metadata while `read_entry()` returns the raw `size` bytes stored in the archive.
2. **Extensions**: Upstream `CabOpener` does not override `Extensions`; GarEx registers `.cab` matching the `CAB/PackDat3` tag prefix.
3. **32-bit offsets and sizes**: Both `offset` and `size` are unsigned 32-bit integers, limiting total archive size to 4 GiB (`0xFFFFFFFF` bytes).
4. **Zero-byte entry at exact EOF**: Upstream `Entry.CheckPlacement(file.MaxOffset)` requires `offset < max_offset` (strict inequality), so a zero-byte entry whose offset equals `file_size` is rejected by GARbro. The GarEx native decoder allows `offset <= file_size` for zero-byte entries while still rejecting any out-of-bounds or overlapping non-empty entry.

---

## Creation (Write Support)

The native creator writes standard uncompressed `CAB/PackDat3` archives:

1. Validates entry count (`1 <= count < 0x40000`).
2. Normalizes each path (`\` → `/`, strips leading `/`), rejects empty/blank names or NUL bytes, encodes as `cp932`, and requires the encoded name length to be at most `0xFF` (255 bytes) so at least one NUL terminator byte remains in the 256-byte field.
3. Enforces unsigned 32-bit limits on payload sizes and final data offsets.
4. Writes the 12-byte header (`b"PackDat3"` + `count`), the `count * 0x10C`-byte index table (`size = unpacked_size = len(payload)`), and the raw payload bytes sequentially.

---

## Bounds & Validation

- File size must be at least `0x0C` bytes for header parsing and `0x0C + count * 0x10C` bytes for the full index.
- Header bytes `[0:8]` must equal `b"PackDat3"`.
- `count` must satisfy `0 < count < 0x40000`.
- Every entry name must be non-empty after splitting at the first NUL byte.
- For every entry: `0 <= offset <= file_size`, `0 <= size <= file_size - offset`, and for non-empty entries `offset >= index_end` (cannot overlap the header/index table).
- Any violation raises `CorruptArchiveError`.
