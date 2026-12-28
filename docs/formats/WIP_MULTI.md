# Will Co. Multi-Frame Image Format (`WIP/MULTI`) Specification

## Overview

The `WIP/MULTI` format is the Will Co. multi-frame image container (`.wip`). A single `.wip` file stores one or more image frames preceded by an 8-byte global header and an array of 24-byte per-frame descriptor records. Opening the archive exposes each frame as a standalone single-frame `.wip` image entry by synthesizing a 32-byte `WIPF` header (`count = 1`) prefixed to that frame's stored payload.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcWIP.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Will/ArcWIP.cs)

---

## File Structure

```text
+-------------------------------------------------------------+
| Global Header (8 bytes)                                     |
| - Signature: "WIPF" (4 bytes, uint32 LE 0x46504957)         |
| - Frame Count (int16 little-endian)                         |
| - Bits Per Pixel / bpp (int16 little-endian)                |
+-------------------------------------------------------------+
| Frame Descriptor Table (0x18 * Frame Count bytes)           |
| Starts at offset 0x08; repeated Frame Count times:          |
| - Frame metadata (0x14 bytes, copied verbatim into entry    |
|   header at offset 0x08..0x1B)                              |
| - Data Size (uint32 little-endian at record + 0x14)         |
+-------------------------------------------------------------+
| Frame Payloads (starts at 0x08 + 0x18 * Frame Count)        |
| Repeated Frame Count times:                                 |
| - Optional 0x400-byte palette (when bpp == 8)               |
| - Frame data (Data Size bytes)                              |
+-------------------------------------------------------------+
```

---

## Header & Bounds Validation

| Offset | Type | Description |
|---|---|---|
| `0x00` | `char[4]` | Magic signature `"WIPF"` (`0x46504957` little-endian) |
| `0x04` | `int16` LE | Frame count (`count > 0`) |
| `0x06` | `int16` LE | Bits per pixel (`bpp`; `8` adds a `0x400`-byte palette per frame) |

Let `data_start = 0x08 + 0x18 * count`. A valid archive requires:
- Total file size `>= 0x20` (32 bytes) so the base `WIPF` header can be read.
- `count > 0` (sanity check matching upstream `IsSaneCount`; since `count` is `int16`, max is `0x7FFF`).
- `data_start <= file_size`.
- For each frame `i`:
  - `entry_offset + raw_size <= file_size`.
  - When `bpp == 8`, the frame's stored size includes the `0x400`-byte palette: `payload_size = raw_size + 0x400`, and `entry_offset + payload_size <= file_size`.

---

## Entry Naming & Prefix Header Synthesis

Each frame `i` (`0 <= i < count`) is exposed as a virtual entry:
- **Name**: `{base_name}#{i:04d}.wip`, where `base_name` is the archive filename without extension.
- **Type**: `"image"`.
- **Synthesized Header (`0x20` bytes)**:
  - Bytes `0x00..0x03`: `"WIPF"` (from global header)
  - Bytes `0x04..0x05`: `1` (`int16` LE — single-frame count)
  - Bytes `0x06..0x07`: `bpp` (from global header)
  - Bytes `0x08..0x1F`: verbatim `0x18`-byte frame descriptor record `i`
- **Stored size (`packed_size`)**: `payload_size` (`raw_size + 0x400` if `bpp == 8`, else `raw_size`).
- **Extracted size (`size`)**: `payload_size + 0x20`.
- **Output bytes (`read_entry`)**: `synthesized_header + file_bytes[entry_offset : entry_offset + payload_size]`.

Archive creation is not supported (`can_write = False`).
