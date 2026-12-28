# AOG/SYS3 (Eushully System3 Engine Audio)

## Overview

`AOG/SYS3` is the audio wrapper format used by Eushully's System3 engine. It prepends a 20-byte (`0x14`) header to a standard Ogg stream.

## Reference

- [GARbro `ArcFormats/Eushully/AudioAOG.cs`](https://github.com/morkt/GARbro/blob/master/ArcFormats/Eushully/AudioAOG.cs)

## Binary Layout

All multi-byte integers are little-endian unless noted otherwise.

| Offset | Size | Field | Description |
|--------|------|-------|-------------|
| `0x00` | 4 | `Signature` | ASCII magic `AOGG` (`0x47474F41` little-endian `uint32`). |
| `0x04` | 16 | `Reserved` | Engine header bytes (opaque; ignored by decoder). |
| `0x14` | 4 | `OggMagic` | ASCII `OggS` capture pattern beginning the embedded Ogg stream. |
| `0x18` | *N* | `OggPayload` | Remainder of the embedded Ogg stream through end of file. |

## Validation Rules

1. The stream must be at least `0x18` (24) bytes long.
2. Bytes at `0x00..0x04` must equal `b"AOGG"`.
3. Bytes at `0x14..0x18` must equal `b"OggS"`.
4. The embedded Ogg payload starting at `0x14` must not exceed `MAX_AUDIO_BYTES` (256 MiB).

## Decoding

Decoding strips the 20-byte (`0x14`) wrapper and returns the raw Ogg byte stream (`container="ogg"`) starting at offset `0x14` through EOF.

## Metadata Extraction

`read_meta()` validates the header and reports `format="AOG/SYS3"` and `container="ogg"`. If the embedded Ogg stream begins with a standard Vorbis identification packet (`\x01vorbis`, version `0`) in the first page, `channels` and `sample_rate` are extracted from it; otherwise they default to `0`.
