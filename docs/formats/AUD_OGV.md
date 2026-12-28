# ShiinaRio OGV (`.ogv`) Audio Format Specification

## Overview

The `OGV` format is an audio container wrapper used by the **ShiinaRio** engine. It wraps a standard Ogg/Vorbis bitstream inside a RIFF-like chunked header beginning with the `OGV\0` signature, followed by a `fmt ` chunk and a `data` chunk.

- **Engine**: ShiinaRio
- **Tag**: `OGV`
- **Aliases**: *(none)*
- **Default Extension**: `.ogv`
- **Output Container**: `ogg`
- **Read/Write**: Read-only
- **Upstream Reference**: [GARbro AudioOGV.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/ShiinaRio/AudioOGV.cs)

---

## Binary Layout

```text
+------------------------------------------------------------------+
| OGV Header (0x0C / 12 bytes):                                    |
|   0x00..0x03: signature = "OGV\x00" (uint32 LE 0x0056474F)       |
|   0x04..0x0B: header fields (8 bytes, skipped)                   |
+------------------------------------------------------------------+
| fmt Chunk Header (0x08 / 8 bytes, at offset 0x0C):               |
|   0x0C..0x0F: tag = "fmt " (4 bytes ASCII)                       |
|   0x10..0x13: fmt_size (uint32 LE)                               |
+------------------------------------------------------------------+
| fmt Chunk Body (fmt_size bytes, at offset 0x14):                 |
|   Skipped (seek forward by fmt_size bytes)                       |
+------------------------------------------------------------------+
| data Chunk Header (0x08 / 8 bytes, at offset 0x14 + fmt_size):   |
|   +0x00..+0x03: tag = "data" (4 bytes ASCII)                     |
|   +0x04..+0x07: data chunk header tail (4 bytes, skipped)        |
+------------------------------------------------------------------+
| Ogg Stream Payload (starting at offset 0x1C + fmt_size, to EOF): |
|   Standard Ogg/Vorbis bitstream starting with "OggS"             |
+------------------------------------------------------------------+
```

---

## Parsing & Validation

1. **Signature Check**: Read the first 4 bytes at offset `0x00`. If fewer than 4 bytes exist or they do not equal `b"OGV\x00"` (`0x0056474F` little-endian), raise `CorruptArchiveError`.
2. **`fmt ` Chunk Check**: Seek to offset `0x0C` and read 8 bytes. If truncated or the first 4 bytes do not equal `b"fmt "`, raise `CorruptArchiveError`. Read `fmt_size` as `uint32 LE` at offset `0x10`.
3. **`data` Chunk Check**: Skip `fmt_size` bytes to offset `0x14 + fmt_size` and read 8 bytes. If out of bounds, truncated, or the first 4 bytes do not equal `b"data"`, raise `CorruptArchiveError`.
4. **Payload Check**: Bytes starting at offset `0x1C + fmt_size` must begin with the 4-byte Ogg capture pattern `b"OggS"`. Missing, truncated, or non-Ogg payloads raise `CorruptArchiveError`.
5. **Size Safety Limit**: Payloads exceeding `MAX_AUDIO_BYTES` (256 MiB) are rejected with `CorruptArchiveError`.
6. **Metadata Extraction** (optional, best-effort): When the first Ogg page carries a Vorbis identification packet (`\x01vorbis` after the 27-byte Ogg page header and segment table), extract:
   - `channels` (`uint8` at packet offset `0x0B`)
   - `sample_rate` (`uint32 LE` at packet offset `0x0C..0x0F`)
   If the packet is absent or shorter than required, `channels` and `sample_rate` default to `0`.
7. **Output**: Unwrapped payload bytes starting at offset `0x1C + fmt_size` to EOF with `container="ogg"`, `format="OGV"`, `bits_per_sample=0`.
