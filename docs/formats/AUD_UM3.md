# Bruns UM3 Audio Format

- **Tag:** `UM3`
- **Engine:** Bruns (UltraMarine3)
- **Extension:** `.um3`
- **Output Container:** `ogg` (Ogg Vorbis / Ogg stream)
- **Reference:** https://github.com/morkt/GARbro/blob/master/ArcFormats/Bruns/AudioUM3.cs

## Overview

UltraMarine3 `.um3` files are standard Ogg Vorbis audio streams whose first `0x800` (2048) bytes are bitwise-inverted (XORed with `0xFF`). All bytes from offset `0x800` onward are stored verbatim.

## Header & Signature

| Offset | Size | Value (encoded) | Value (decoded) | Description |
|-------:|-----:|-----------------|-----------------|-------------|
| `0x00` | 4 | `0xB0 0x98 0x98 0xAC` (`0xAC9898B0` LE) | `b"OggS"` (`0x4F 0x67 0x67 0x53`) | Bitwise-inverted Ogg page capture pattern (`~'OggS'`) |

## Decoding Algorithm

1. Verify that the first 4 bytes equal `b"\xb0\x98\x98\xac"` (`b"OggS"` XOR `0xFF`).
2. Enforce minimum Ogg page header length (27 bytes) and the safety cap (`MAX_AUDIO_BYTES`, 256 MiB).
3. XOR bytes in the range `[0x00, min(length, 0x800))` with `0xFF`; copy bytes at offset `>= 0x800` unchanged.
4. Return the resulting bytes as a standard `ogg` container.

## Metadata Inspection

When the decoded stream starts with a valid Ogg Vorbis identification header page (`b"OggS"` header followed by packet `b"\x01vorbis"`), `channels` (offset `+11`, uint8) and `sample_rate` (offset `+12`, uint32 LE) are extracted into `AudioMeta`. For non-Vorbis Ogg streams, `sample_rate` and `channels` default to `0`.
