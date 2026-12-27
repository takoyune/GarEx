# Noesis IGA Format Specification

## Overview

The `IGA` format is a resource archive container used by the **Noesis** engine (`.iga` files). It stores a header followed by variable-length packed-integer directory and filename tables, and XOR-obfuscated entry payloads.

- **Developer / Engine**: Noesis
- **Tag**: `IGA`
- **Aliases**: `NOESIS/IGA`, `IGA0`
- **Default Extension**: `.iga`
- **Read/Write**: Read & Write (`can_write = True`)
- **Upstream Reference**: [GARbro ArcIGA.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Noesis/ArcIGA.cs)

---

## Binary Layout

```text
+-------------------------------------------------------------------+
| Header (16 bytes / 0x10):                                         |
|   0x00: magic = "IGA0" (uint32 LE = 0x30414749)                   |
|   0x04..0x0F: reserved / unused (12 bytes; written as 0x00)       |
+-------------------------------------------------------------------+
| Index Section (starting at 0x10):                                 |
|   index_length (packed uint)                                      |
|   Repeated until position == index_start + index_length:          |
|     name_offset (packed uint)                                     |
|     offset (packed uint; relative to data_offset)                 |
|     size (packed uint)                                            |
+-------------------------------------------------------------------+
| Names Section:                                                    |
|   names_length (packed uint)                                      |
|   Sequential packed strings for each entry (CP932)                |
+-------------------------------------------------------------------+
| Entry Payloads (starting at data_offset = names_start +           |
|                 names_length):                                    |
|   XOR-obfuscated entry bytes                                      |
+-------------------------------------------------------------------+
```

---

## Packed Unsigned Integer Encoding

Values in the directory and filename sections use a 7-bit big-endian-order variable-length integer terminated by LSB `1`:

- Read bytes while `(val & 1) == 0`:
  - `val = (val << 7) | byte`
- Return `val >> 1`.

Encoding splits an unsigned 32-bit integer into 7-bit chunks (most-significant first):

- Non-final bytes: `(chunk << 1)` (bit 0 is `0`).
- Final byte: `(chunk << 1) | 1` (bit 0 is `1`).

---

## Packed String Encoding

Each filename is stored as `name_length` consecutive packed unsigned integers, where each decoded integer represents one byte (0–255), decoded as **CP932**:

- For entry `i` with `i + 1 < count`: `name_length = entry[i + 1].name_offset - entry[i].name_offset`.
- For the last entry: `name_length = names_length - entry[i].name_offset`.

---

## Payload Obfuscation

Entry payloads are transformed with a symmetric byte-wise XOR key:

```text
key = 0xFF if entry.name ends with ".s" (case-insensitive) else 0x00
decoded[i] = raw[i] ^ (((i + 2) ^ key) & 0xFF)
```

Because XOR is self-inverse, archive creation applies the exact same transform when writing payloads.

---

## Creation (Write Support)

The native creator produces `IGA0` archives compatible with the upstream reader:

1. Validates entry count (`1 <= count < 0x40000`).
2. Normalizes paths (`\` → `/`, strips leading `/`), rejects empty names, NUL bytes, and names longer than `1024` bytes.
3. Enforces ASCII filenames so each packed byte occupies 1 byte in the stream, ensuring `names_length` matches both `data_offset` and the packed character count.
4. Enforces `uint32` limits on offsets, sizes, and table lengths.
5. Writes the 16-byte header (`IGA0` + 12 zero bytes), packed index, packed names, and XOR-transformed payloads.

---

## Bounds & Validation

- File size must be at least `16` bytes (`0x10`).
- `magic` must equal `b"IGA0"`.
- Packed integers must terminate within `5` bytes and fit within `uint32` (`<= 0xFFFFFFFF`).
- `index_length` must be non-zero and fit within the remaining file; directory entries must align cleanly with `index_end`.
- `names_length` must fit within the remaining file.
- `name_offset` values must be monotonic and `<= names_length`; each entry name must be non-empty, `<= 1024` bytes, valid CP932, and stay within the names section.
- Entry placement must satisfy `data_offset + rel_offset + size <= file_size`.
- Any violation raises `CorruptArchiveError`.
