# RealLive OWP Audio Format

- **Tag:** `OWP`
- **Engine:** RealLive
- **Extension:** `.owp`
- **Output Container:** `ogg` (Ogg Vorbis / Ogg stream)
- **Reference:** https://github.com/morkt/GARbro/blob/master/ArcFormats/RealLive/AudioOWP.cs

## Overview

RealLive `.owp` files are standard Ogg audio streams obfuscated with a constant single-byte XOR key (`0x39`) applied to every byte of the file.

## Header & Signature

| Offset | Size | Value (encoded) | Value (decoded) | Description |
|-------:|-----:|-----------------|-----------------|-------------|
| `0x00` | 4 | `0x76 0x5E 0x5E 0x6A` (`0x6A5E5E76` LE) | `b"OggS"` (`0x4F 0x67 0x67 0x53`) | Ogg page capture pattern XORed with `0x39` |

## Decoding Algorithm

1. Verify that the first 4 bytes equal `b"\x76\x5e\x5e\x6a"` (`b"OggS"` XOR `0x39`).
2. Enforce minimum Ogg page header length (27 bytes) and the safety cap (`MAX_AUDIO_BYTES`, 256 MiB).
3. XOR every byte of the input stream with `0x39`.
4. Return the resulting bytes as a standard `ogg` container.

## Metadata Inspection

When the decoded stream starts with a valid Ogg Vorbis identification header page (`b"OggS"` header followed by packet `b"\x01vorbis"`), `channels` (offset `+11`, uint8) and `sample_rate` (offset `+12`, uint32 LE) are extracted into `AudioMeta`. For non-Vorbis Ogg streams, `sample_rate` and `channels` default to `0`.
