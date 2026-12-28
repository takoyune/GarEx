# Crowd EOG (`.eog`, `.amb`) Audio Format Specification

## Overview

The `EOG` format is an audio wrapper used by the **Crowd** engine. It prepends an 8-byte header beginning with the `CRM\0` signature in front of a standard Ogg/Vorbis bitstream.

- **Engine**: Crowd
- **Tag**: `EOG`
- **Aliases**: *(none)*
- **Default Extensions**: `.eog`, `.amb`
- **Output Container**: `ogg`
- **Read/Write**: Read-only
- **Upstream Reference**: [GARbro AudioEOG.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Crowd/AudioEOG.cs)

---

## Binary Layout

```text
+------------------------------------------------------------------+
| EOG Wrapper Header (0x08 / 8 bytes):                             |
|   0x00..0x03: magic = "CRM\x00" (uint32 LE 0x004D5243)           |
|   0x04..0x07: reserved / engine header bytes (4 bytes, skipped)  |
+------------------------------------------------------------------+
| Ogg Stream Payload (starting at offset 0x08, to EOF):            |
|   Standard Ogg/Vorbis bitstream starting with "OggS"             |
+------------------------------------------------------------------+
```

---

## Parsing & Validation

1. **Header Check**: Read the 8-byte wrapper header. If fewer than 8 bytes remain or bytes `0x00..0x03` do not equal `b"CRM\x00"` (`0x004D5243` little-endian), raise `CorruptArchiveError`.
2. **Payload Check**: Bytes starting at offset `0x08` must begin with the 4-byte Ogg capture pattern `b"OggS"`. Missing, truncated, or non-Ogg payloads raise `CorruptArchiveError`.
3. **Size Safety Limit**: Payloads exceeding `MAX_AUDIO_BYTES` (256 MiB) are rejected with `CorruptArchiveError`.
4. **Metadata Extraction** (optional, best-effort): When the first Ogg page carries a Vorbis identification packet (`\x01vorbis` after the 27-byte Ogg page header and segment table), extract:
   - `channels` (`uint8` at packet offset `0x0B`)
   - `sample_rate` (`uint32 LE` at packet offset `0x0C..0x0F`)
   If the packet is absent or shorter than required, `channels` and `sample_rate` default to `0`.
5. **Output**: Unwrapped payload bytes starting at offset `0x08` with `container="ogg"`, `format="EOG"`, `bits_per_sample=0`.
