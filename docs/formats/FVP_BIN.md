# Favorite View Point (FVP) Resource Archive (`BIN/ACPXPK`) Specification

## Overview

The `BIN/ACPXPK` archive format is the primary resource packaging format used by the Favorite View Point (FVP) visual novel engine (used across titles by Unison Shift, Favorite, and affiliated studios, including *Wasurenagusa ~Forget-me-Not~*, *Hoshizora no Memoria*, and related visual novels). The archives typically use the `.bin` file extension and store game script bytecode, images, audio, and headers.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Favorite/ArcFVP.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Favorite/ArcFVP.cs)

---

## File Structure

An FVP archive consists of an 8-byte magic header, a 4-byte entry count, a contiguous 40-byte-per-entry directory table, and sequential file payloads:

```
+-------------------------------------------------------------+
| Header: 8-byte Signature (ASCII "ACPXPK01" or "ACP_PK.1")   |
+-------------------------------------------------------------+
| File Count: 4-byte uint32 (little-endian)                   |
+-------------------------------------------------------------+
| Directory Entries (40 bytes * count)                        |
| - File Name (32 bytes CP932 / ASCII, null-padded)           |
| - Absolute Payload Offset (uint32 little-endian)            |
| - Packed / Stored Size (uint32 little-endian)               |
+-------------------------------------------------------------+
| File Payloads                                               |
| - Raw data OR "acp\0" compressed LZW streams                |
+-------------------------------------------------------------+
```

---

## Directory Entries (40 bytes each)

Beginning at offset `0x0C`, each indexed file record occupies exactly 40 (`0x28`) bytes:

| Offset | Type | Description |
|---|---|---|
| `+0x00` | `char[32]` | File name (CP932 / Shift-JIS, null-padded up to 32 bytes) |
| `+0x20` | `uint32` | Absolute byte offset to payload in the archive |
| `+0x24` | `uint32` | Payload size in bytes |

---

## Payload Compression & Decompression (`acp\0` LZW)

Paylod streams can be stored uncompressed or compressed:
- If `payload_size > 8` and the payload begins with the 4-byte signature `b"acp\x00"`:
  - Offset `+0x04`: 4-byte big-endian unsigned integer specifying the `unpacked_size`.
  - Offset `+0x08`: LZW compressed bitstream extending for `payload_size - 8` bytes.
- Otherwise, the payload is raw verbatim bytes.

### LZW Bitstream & Dictionary

1. Bits are read MSB-first (`MsbBitStream`) with an initial `token_width = 9`.
2. An internal dictionary table (`lzw_dict`) of size `0x8900` (35,072 integers) tracks past decompressed string start offsets in the destination buffer.
3. Special control tokens:
   - `0x100`: End of compressed stream.
   - `0x101`: Increase token bit width (`token_width += 1`, maximum 24 bits).
   - `0x102`: Reset dictionary (`token_width = 9; dict_pos = 0`).
4. Data tokens:
   - Record dictionary position: `lzw_dict[dict_pos] = dst; dict_pos += 1`.
   - Literal token (`token < 0x100`): output literal byte `output[dst] = token; dst += 1`.
   - Back-reference token (`token >= 0x103`):
     - Index: `dict_index = token - 0x103`.
     - Source position: `src = lzw_dict[dict_index]`.
     - Copy length: `count = min(unpacked_size - dst, lzw_dict[dict_index + 1] - src + 1)`.
     - Copy `count` overlapping bytes from `output[src]` to `output[dst]`.

---

## Archive Creation (`CanWrite = True`)

To create an FVP `BIN/ACPXPK` archive:
1. Write 8-byte signature: `b"ACPXPK01"`.
2. Write 4-byte entry count (`uint32` little-endian).
3. Compute `base_offset = 12 + (count * 40)`.
4. Write directory entries:
   - File name encoded in CP932 padded to 32 bytes with nulls.
   - Absolute offset of file payload.
   - Payload size.
5. Write sequential file payloads at their respective offsets.

