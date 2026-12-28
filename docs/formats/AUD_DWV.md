# SYSD DWV Audio Format

- **Tag:** `DWV`
- **Engine:** SYSD
- **Extension:** `.dwv`
- **Output Container:** `wav` (RIFF/WAVE PCM)
- **Reference:** https://github.com/morkt/GARbro/blob/master/ArcFormats/SysD/AudioDWV.cs

## Overview

SYSD `.dwv` files store raw little-endian PCM audio preceded by a fixed 28-byte (`0x1C`) header describing the file length, wave format fields, and PCM payload size.

## Header Layout

All multi-byte integers are little-endian.

| Offset | Size | Type | Field | Description |
|-------:|-----:|------|-------|-------------|
| `0x00` | 2 | ASCII | `signature` | Must be `b"DW"` (`0x5744` LE) |
| `0x02` | 2 | uint16 | `reserved` | Unused by the decoder (typically `0x0000`) |
| `0x04` | 4 | uint32 | `file_size` | Total stream length in bytes; must equal the input length |
| `0x08` | 2 | uint16 | `format_tag` | WAVE format tag (`1` for uncompressed PCM) |
| `0x0A` | 2 | uint16 | `channels` | Number of audio channels |
| `0x0C` | 4 | uint32 | `samples_per_second` | Sample rate in Hz |
| `0x10` | 4 | uint32 | `average_bytes_per_second` | Byte rate (`sample_rate * block_align`) |
| `0x14` | 2 | uint16 | `block_align` | Bytes per sample frame |
| `0x16` | 2 | uint16 | `padding` | Unused by the decoder |
| `0x18` | 4 | uint32 | `pcm_size` | Length of raw PCM payload starting at offset `0x1C` |

## Decoding Algorithm

1. Verify that the stream length is at least `0x1C` (28) bytes.
2. Read the 28-byte header and verify:
   - Bytes `0x00..0x01` equal `b"DW"`.
   - `file_size` at `0x04` equals the actual stream length.
3. Unpack `format_tag`, `channels`, `samples_per_second`, `average_bytes_per_second`, `block_align`, and `pcm_size`.
4. Validate `format_tag == 1`, `channels > 0`, and `samples_per_second > 0`.
5. Compute `bits_per_sample = (average_bytes_per_second * 8) // samples_per_second // channels` and validate it is one of `8`, `16`, `24`, or `32`.
6. Enforce `pcm_size <= MAX_AUDIO_BYTES` (256 MiB) and `0x1C + pcm_size <= file_size`.
7. Read `pcm_size` bytes starting at offset `0x1C` and wrap them in a standard RIFF/WAVE PCM container.
