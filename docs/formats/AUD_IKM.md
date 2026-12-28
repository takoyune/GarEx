# MicroVision Audio Format (`IKM`) Specification

## Overview

The `IKM` format is a thin wrapper container used by MicroVision titles to store an embedded Ogg Vorbis audio stream at the end of the file.

Canonical upstream reference:
- Upstream C# implementation: [https://github.com/morkt/GARbro/blob/master/ArcFormats/MicroVision/AudioIKM.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/MicroVision/AudioIKM.cs)

---

## Binary Layout

```
+-------------------------------------------------------------+
| Header (0x40 = 64 bytes at 0x00):                           |
| - 0x00..0x03: Magic signature "IKM\0" (0x004D4B49 LE)       |
| - 0x04..0x23: Unknown / reserved (32 bytes)                 |
| - 0x24..0x27: Ogg payload length in bytes (uint32 LE)       |
| - 0x28..0x3F: Unknown / reserved (24 bytes)                 |
+-------------------------------------------------------------+
| Optional padding / metadata (variable length >= 0)          |
+-------------------------------------------------------------+
| Ogg Vorbis Payload at (file_length - ogg_length):           |
| - Exact byte length: ogg_length                             |
| - Begins with Ogg page capture pattern "OggS"               |
+-------------------------------------------------------------+
```

---

## Header Fields

| Offset | Size | Type | Description |
|---|---|---|---|
| `0x00` | 4 | `char[4]` | Magic signature `"IKM\0"` (`0x004D4B49` LE). |
| `0x04` | 32 | `bytes` | Unknown / reserved header fields. |
| `0x24` | 4 | `uint32` | `ogg_length`: byte length of the trailing Ogg Vorbis stream. |
| `0x28` | 24 | `bytes` | Unknown / reserved header fields. |

---

## Extraction Algorithm

1. Read the first `0x40` (64) bytes as the header.
2. Verify the first 4 bytes equal `b"IKM\x00"`.
3. Read `ogg_length` as a little-endian `uint32` at header offset `0x24`.
4. Compute the embedded Ogg stream region:
   - `ogg_offset = file_length - ogg_length`
   - `ogg_size = ogg_length`
5. Extract the slice `[ogg_offset, ogg_offset + ogg_size)` as an `ogg` container stream.

---

## Validation Rules

- Stream must be seekable with known length (`file_length >= 0`).
- `file_length` must be at least `0x40` bytes.
- Magic bytes at `0x00..0x04` must equal `b"IKM\x00"`.
- `ogg_length` must satisfy `0 < ogg_length <= MAX_AUDIO_BYTES`.
- `ogg_length` must not exceed `file_length - 0x40` (so `ogg_offset >= 0x40` and `ogg_offset + ogg_length == file_length`).
- The embedded stream at `ogg_offset` must begin with the 4-byte Ogg capture pattern `b"OggS"`.

---

## Metadata Extraction

When the trailing Ogg stream starts with a valid Ogg page containing a Vorbis identification header packet (`0x01`, `b"vorbis"`, `version == 0`):
- `channels` is read as `uint8` at packet offset `11`.
- `sample_rate` is read as `uint32` LE at packet offset `12`.

If the Ogg page does not carry a complete Vorbis identification header, `channels` and `sample_rate` default to `0`.
