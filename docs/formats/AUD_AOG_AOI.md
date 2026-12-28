# AOG (Aoi Engine Audio)

## Overview

- **Tag:** `AOG`
- **Kind:** audio
- **Extensions:** `.aog` (extensionless or engine-specific names may also occur)
- **Container Output:** `ogg` (Ogg/Vorbis stream)
- **Signature:** `AoiOgg` at offset `0x00` (`0x4F696F41` `'AoiO'` 32-bit little-endian prefix)
- **Reference:** https://github.com/morkt/GARbro/blob/master/ArcFormats/Aoi/AudioAOG.cs

## Binary Layout

The decoder inspects the first `0x3C` (60) bytes of the stream.

| Offset | Size | Field | Value / Notes |
| --- | --- | --- | --- |
| `0x00` | `0x06` | `signature` | ASCII `"AoiOgg"` |
| `0x06` | `0x06` | `unknown_06` | Engine header bytes (ignored) |
| `0x0C` | `0x06` | `mode_tag` | Optional ASCII `"Decode"` marker for Layout B |
| `0x12` | `0x1A` | `unknown_12` | Engine header bytes (ignored) |
| `0x2C` | `0x04` | `ogg_magic_a` | ASCII `"OggS"` if Layout A |
| `0x30` | `0x08` | `unknown_30` | Extra header bytes present only in Layout B |
| `0x38` | `0x04` | `ogg_magic_b` | ASCII `"OggS"` if Layout B (`mode_tag == "Decode"`) |

## Offset Resolution Rules

1. Read at least `0x3C` bytes from offset `0x00`. If fewer bytes are available, the stream is truncated/invalid.
2. Verify bytes `0x00..0x06` equal ASCII `"AoiOgg"`.
3. **Layout A (standard wrapper):** If bytes `0x2C..0x30` equal ASCII `"OggS"`, the embedded Ogg stream begins at offset `0x2C` and runs to EOF.
4. **Layout B (`Decode` wrapper):** Else if bytes `0x0C..0x12` equal ASCII `"Decode"` and bytes `0x38..0x3C` equal ASCII `"OggS"`, the embedded Ogg stream begins at offset `0x38` and runs to EOF.
5. Otherwise, reject the stream as invalid.

## Decoding

No decryption or decompression is performed on the payload itself. Decoding unwraps the stream by slicing from the resolved Ogg offset (`0x2C` or `0x38`) to EOF and returning it as an `ogg` container.

If the embedded Ogg page begins with a valid Vorbis identification packet (`\x01vorbis`), channel count and sample rate can be inspected from the first packet without external dependencies:

- Ogg page header: `27` bytes fixed header; byte `26` is `page_segments`, followed by `page_segments` lacing bytes.
- Vorbis identification packet payload:
  - `+0x00..0x07`: `b"\x01vorbis"`
  - `+0x07..0x0B`: `vorbis_version` (u32 LE, typically `0`)
  - `+0x0B`: `audio_channels` (u8)
  - `+0x0C..0x10`: `audio_sample_rate` (u32 LE)

## Validation & Safety

- Reject streams shorter than `0x3C` bytes with `CorruptArchiveError`.
- Reject streams whose signature does not match `"AoiOgg"` or that lack a valid `"OggS"` marker at `0x2C` (or `0x38` with `"Decode"` at `0x0C`) with `CorruptArchiveError`.
- Enforce the `MAX_AUDIO_BYTES` (256 MiB) safety limit on the extracted Ogg payload.
