# KScript Engine Resource Archive (`KPC`) Specification

## Overview

The `KPC` format is a flat, uncompressed resource archive container used by the **KScript** game engine. It begins with a 32-byte (`0x20`) header containing the `SCRPACK1` signature, followed by a single-byte XOR-obfuscated (`0x45`) directory index table and raw uncompressed entry payloads.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/KScript/ArcKPC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/KScript/ArcKPC.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (0x20 / 32 bytes at 0x00):                           |
| - Magic Signature: "SCRPACK1" (8 bytes, at +0x00)           |
| - Entry Count (int32 LE, at +0x08)                          |
| - Index Size (uint32 LE, at +0x0C)                          |
| - Reserved / Padding (16 bytes, at +0x10..+0x1F)            |
+-------------------------------------------------------------+
| XOR-Obfuscated Index Table (index_size bytes at 0x20):      |
|   Every byte XORed with 0x45                                |
|   0x20 (32) bytes per entry                                 |
+-------------------------------------------------------------+
| Raw Entry Payloads (starting at 0x20 + index_size)          |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 8 | `char[8]` | Magic signature: `SCRPACK1` (`0x50524353` LE followed by ASCII `ACK1`). |
| `0x08` | 4 | `int32` | Number of archive entries (`count`). Must satisfy `0 < count < 0x40000`. |
| `0x0C` | 4 | `uint32` | Size of the XOR-obfuscated index table in bytes (`index_size`). |
| `0x10` | 16 | `byte[16]` | Reserved header bytes (zero-filled on write). |

---

## Index Entry Layout (`0x20` / 32 bytes per entry, after XOR `0x45`)

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 24 | `char[24]` | Null-terminated ASCII/CP932 filename (must decode to non-empty, non-whitespace text). |
| `0x18` | 4 | `uint32` | Absolute byte offset of entry payload in archive. |
| `0x1C` | 4 | `uint32` | Uncompressed payload size in bytes. |

---

## Compression & Container Properties

- Flat (non-hierarchical) resource archive.
- Index table obfuscation: every byte in `[0x20, 0x20 + index_size)` is XORed with `0x45`.
- Uncompressed raw payloads (`packed_size = None`).

---

## Validation Rules

1. `file_size >= 0x20`.
2. Signature at `0x00..0x08` must equal `b"SCRPACK1"`.
3. `0 < count < 0x40000`.
4. `index_size >= count * 0x20`.
5. `data_offset = 0x20 + index_size` must satisfy `data_offset <= file_size`.
6. After XORing the index bytes with `0x45`, every entry's decoded filename must be non-empty and not whitespace-only.
7. Every entry's byte range must satisfy `data_offset <= offset <= file_size` and `size <= file_size - offset`.

---

## Writing

- Writes a standard `SCRPACK1` header with zero-filled reserved bytes (`0x10..0x1F`).
- Encodes flat basenames as CP932/ASCII null-padded to 24 bytes (rejects empty, whitespace-only, null-containing, or >24-byte encoded names).
- XORs the entire index table (`count * 0x20` bytes) with `0x45`.
- Appends raw entry payloads sequentially starting at `0x20 + index_size`.
