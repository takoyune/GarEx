# Xuse XARC/XUSE Format Specification

## Overview

The `XARC/XUSE` format is an uncompressed flat resource archive container used by **Xuse**. It stores a fixed header with an offset table pointing to self-describing `DATA` entry records whose CP932 filenames are obfuscated with a 4-bit nibble rotation (`rotl4`).

- **Developer / Engine**: Xuse
- **Tag**: `XARC/XUSE`
- **Aliases**: `XUSE/XARC`, `XARC`
- **Default Extensions**: `.arc`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcXARC.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Xuse/ArcXARC.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (8 bytes):                                                 |
|   0x00: magic = "XARC" (uint32 LE = 0x43524158)                   |
|   0x04: count (int32 LE, 0 < count < 0x40000)                     |
+-------------------------------------------------------------------+
| Offset Table (count * 4 bytes, starting at 0x08):                 |
|   offsets[0..count-1] (uint32 LE, offsets[0] == count * 4 + 10)   |
+-------------------------------------------------------------------+
| Header Gap (2 bytes, at 0x08 + count * 4):                        |
|   reserved/padding (0x0000 when created)                          |
+-------------------------------------------------------------------+
| Entry Records (each located at offsets[i]):                       |
|   +0x00: magic = "DATA" (4 bytes ASCII)                           |
|   +0x04: metadata/reserved (0x14 bytes, zeros when created)       |
|   +0x18: name_length (uint16 LE)                                  |
|   +0x1A: reserved (uint16 LE, 0 when created)                     |
|   +0x1C: size (uint32 LE, uncompressed payload size)              |
|   +0x20: encrypted_name (name_length bytes, CP932, rotl4 per byte)|
|   +0x20 + name_length: padding (2 bytes, 0x0000 when created)     |
|   +0x22 + name_length: raw entry payload (size bytes)             |
+-------------------------------------------------------------------+
```

---

## Header

| Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `0x00` | `char[4]` | `magic` | Must equal `b"XARC"` (`0x43524158` little-endian). |
| `0x04` | `int32 LE` | `count` | Number of entries. Must satisfy `0 < count < 0x40000`. |
| `0x08` | `uint32[count] LE` | `offsets` | Absolute byte offsets to each entry's `DATA` record. |
| `0x08 + count*4` | `uint8[2]` | `gap` | Two-byte gap so `offsets[0] == count * 4 + 10`. |

---

## Entry Record (`DATA`)

Each entry begins at `record_offset = offsets[i]`:

| Relative Offset | Type | Field | Description |
| --- | --- | --- | --- |
| `+0x00` | `char[4]` | `magic` | Must equal `b"DATA"`. |
| `+0x04` | `uint8[0x14]` | `meta` | 20 bytes of metadata/reserved data (written as zeros). |
| `+0x18` | `uint16 LE` | `name_length` | Length in bytes of the obfuscated CP932 filename. |
| `+0x1A` | `uint16 LE` | `reserved` | Two reserved bytes (written as zero). |
| `+0x1C` | `uint32 LE` | `size` | Uncompressed payload size in bytes. |
| `+0x20` | `uint8[name_length]` | `encrypted_name` | Filename encoded in CP932 with each byte rotated left by 4 bits (`rotl4`). |
| `+0x20 + name_length` | `uint8[2]` | `pad` | Two-byte separator before payload (written as zeros). |
| `+0x22 + name_length` | `uint8[size]` | `payload` | Raw uncompressed file bytes. |

### Name Obfuscation (`rotl4`)

Each byte `b` of the CP932-encoded filename is transformed by swapping its high and low 4-bit nibbles:

```python
((b << 4) | (b >> 4)) & 0xFF
```

Because `rotl4` is an involution, the same operation both encrypts and decrypts filenames. Backslashes are normalized to `/`.

---

## Creation (Write Support)

The native creator writes uncompressed `XARC/XUSE` archives:

1. Validates entry count (`1 <= count < 0x40000`).
2. Normalizes each path (`\` → `/`, strips leading `/`), rejects empty names or NUL bytes, encodes in CP932, and enforces the `uint16` name length limit.
3. Enforces `uint32` limits on all entry sizes and offsets.
4. Writes the 8-byte `XARC` header, the `count`-entry `uint32 LE` offset table, a 2-byte zero gap, and each `DATA` record (zeroed `0x14`-byte metadata block, `name_length`, `0`, `size`, `rotl4`-encoded name, 2 zero bytes, and raw payload).

---

## Bounds & Validation

To safely reject corrupt or truncated archives, the decoder enforces:

- File size must cover at least the header, first offset, and 2-byte gap (`>= 14` bytes).
- `magic` must equal `b"XARC"`.
- `count` must satisfy `0 < count < 0x40000`.
- `first_offset` (`offsets[0]`) must exactly equal `count * 4 + 10` and fit within the file.
- For every entry record:
  - `record_offset >= first_offset` and `record_offset + 0x22 <= file_size`.
  - Record magic must equal `b"DATA"`.
  - `record_offset + 0x22 + name_length <= file_size`.
  - `size <= file_size - (record_offset + 0x22 + name_length)`.
- Any violation raises `CorruptArchiveError`.
