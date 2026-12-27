# Caramel BOX Resource Archive (`ARC3`) Specification

## Overview

The `ARC3` archive format is the proprietary container format used by Caramel BOX visual novel engines (e.g. *Shuumatsu Shoujo Gensou Alicematic*, *Otome wa Boku ni Koishiteru* / *Otoboku*, *Blue Blaster*, and related titles). Archives commonly use `.bin`, `.ar3`, or `.ac3` extensions.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/CaramelBox/ArcARC3.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/CaramelBox/ArcARC3.cs)

---

## File Header & Structure

The archive starts with a 32-byte header:

| Offset | Type | Description |
|---|---|---|
| `0x00` | `char[4]` | Magic identifier: ASCII `arc3` (`0x61 0x72 0x63 0x33`) |
| `0x04` | `uint32` (BE) | Format version (e.g., 2) |
| `0x08` | `uint32` (BE) | Cluster alignment size (e.g., 2048 bytes) |
| `0x0C` | `uint32` (BE) | Base cluster offset for data placement |
| `0x10` | `uint32` (BE) | Reserved / flags |
| `0x14` | `uint32` (BE) | Reserved |
| `0x18` | `uint32` (BE) | Index cluster offset ($\text{index\_offset}$) |
| `0x1C` | `uint32` (BE) | Index size in bytes ($\text{index\_size}$) |

The compressed/packed file index begins at:
$$\text{index\_start} = \text{index\_offset} \times \text{cluster\_size}$$

---

## Index Parsing & Huffman-like Delta Filename Encoding

The index stream uses an incremental delta-encoding scheme for filenames to compress repetitive directory structures:
A 16-byte internal buffer (`name_buffer`) maintains the active filename.

For each entry in the index:
1. Read 1 byte `b`:
   $$\text{name\_offset} = b \gg 4$$
   $$\text{name\_length} = b \ \& \ 0\text{xF}$$
2. Decode name delta:
   - If $\text{name\_offset} \ne 0\text{xF}$:
     Read $\text{name\_length}$ bytes from stream into $\text{name\_buffer}[\text{name\_offset} \dots \text{name\_offset} + \text{name\_length}]$. Current name length becomes $\text{name\_offset} + \text{name\_length}$.
   - Else if $\text{name\_length} == 0\text{xF}$:
     Increment the last character in the buffer: $\text{name\_buffer}[\text{len} - 1] = \text{name\_buffer}[\text{len} - 1] + 1$.
   - Else if $\text{name\_length} \ne 0$:
     Read $\text{name\_length}$ bytes into $\text{name\_buffer}[0 \dots \text{name\_length}]$. Current name length becomes $\text{name\_length}$, and $\text{new\_name} = \text{true}$.
   - Else ($\text{name\_offset} == 0\text{xF}$ and $\text{name\_length} == 0$):
     Read 24-bit big-endian offset:
     $$\text{off} = \left|\text{BE24}(\text{stream}) - \text{index\_offset}\right|$$
     Update previous entry's offset if $\text{off} < \text{last\_entry\_offset}$.
3. Read 24-bit big-endian cluster pointer:
   $$\text{last\_entry\_offset} = \text{BE24}(\text{stream})$$
   Advance stream position by 3 bytes. If $\text{new\_name}$ is true, advance by an additional 3 bytes.
4. Construct file name:
   In `name_buffer`, the first 3 bytes represent the file extension (`ext`), and bytes starting from index 3 up to `current_name_length` represent the base name (`stem`).
   $$\text{filename} = \text{stem} + \text{"."} + \text{ext}$$
5. File placement offset:
   $$\text{offset} = (\text{last\_entry\_offset} + \text{base\_offset}) \times \text{cluster\_size}$$

---

## Per-File Descriptor Header (0x20 bytes)

At each entry's cluster offset, a 32-byte descriptor header defines file metadata:

| Offset | Type | Description |
|---|---|---|
| `+0x08` | `uint32` (BE) | File payload size in bytes |
| `+0x14` | `uint32` (BE) | Flags. If `Flags == 2`, the payload is XOR-encrypted |

Following the 32-byte header (at `offset + 0x20`), check payload compression:
- If encrypted (`Flags == 2`), the stream bytes are inverted ($\sim b \ \& \ 0\text{xFF}$).
- Check magic signature:
  If signature starts with `0x7A6C` (ASCII `lz` in little-endian order / `b'lz'`):
  - File is compressed using Caramel BOX LZE format (`IsPacked = True`).
  - Read `unpacked_size` at `offset + 0x22` (4-byte big-endian integer, XOR'd with `0xFFFFFFFF` if encrypted).
  - Data payload starts at `offset + 0x26`, size is `size - 6`.

---

## Long Filename Table (`longinfo.$$$`)

If the archive contains an entry named `longinfo.$$$`:
The table is unpacked and decrypted. It maps numeric placeholder filenames (e.g. `*0000000.$$$`) to real filenames (e.g. `sys_cancel.wav`):

| Offset | Type | Description |
|---|---|---|
| `0x00` | `uint32` (LE) | Number of name mappings |
| `+0x04` | Array of `(uint32, uint32)` | Pairs of `(key_offset, value_offset)` relative to `names_pos` |
| `names_pos` | Null-terminated CP932 strings | Key and value strings |

All placeholder entries are replaced with their real names. Any remaining asterisks (`*`) in entry names are replaced with fullwidth asterisks (`＊` / `\uff0a`) for filesystem safety.

---

## LZE Decompression Algorithm

Compressed streams consist of sequential chunks starting with a 4-byte header:
- `b"ze"` (ASCII 2 bytes)
- `chunk_length` (uint16 big-endian, unpacked size of the chunk)

Bits are consumed using an MSB bitstream reading 2 bytes at a time (`LzBitStream`).
Integers are encoded with leading zero-bit counting:
$$\text{length} = \text{count\_leading\_zeros}(), \quad \text{val} = (1 \ll \text{length}) \mid \text{read\_bits}(\text{length})$$

The LZ sliding-window copies previously decompressed bytes using:
$$\text{output}[\text{dst}] = \text{output}[\text{dst} - \text{offset}]$$

