# OGGPAK (Key Audio Resource)

**Tag:** `OGGPAK`
**Kind:** Audio container wrapper
**Extensions:** *(none specified)*
**Embedded Container:** Ogg (`OggS`)
**Write Support:** No
**Reference:** https://github.com/morkt/GARbro/blob/master/ArcFormats/Key/AudioOGGPAK.cs

## Overview

`OGGPAK` is a minimal wrapper format used by Key titles to store an embedded Ogg audio stream behind a fixed 15-byte (`0x0F`) header.

## Header Layout

All multi-byte integers are little-endian.

| Offset | Size | Type | Field | Description |
| --- | --- | --- | --- | --- |
| `0x00` | `6` | ASCII | `signature` | Magic bytes `"OGGPAK"` (`4F 47 47 50 41 4B`) |
| `0x06` | `5` | bytes | `reserved` | Unparsed header bytes |
| `0x0B` | `4` | `uint32` | `length` | Byte length of the embedded Ogg payload |

Note: GARbro advertises the 4-byte numeric signature `0x5047474F` (`"OGGP"`), while `TryOpen` verifies the full 6-byte ASCII prefix `"OGGPAK"`.

## Payload

| Offset | Size | Description |
| --- | --- | --- |
| `0x0F` | `length` | Raw Ogg stream bytes passed directly to an Ogg decoder |

## Validation Rules

1. The stream must contain at least `0x0F` (15) bytes.
2. Bytes `0x00..0x05` must equal `b"OGGPAK"`.
3. `length` must be greater than `0` and must not exceed `MAX_AUDIO_BYTES` (256 MiB).
4. At least `length` bytes must remain after offset `0x0F`.

## Decoding

1. Validate the 15-byte header and read `length` from offset `0x0B`.
2. Extract exactly `length` bytes starting at offset `0x0F`.
3. Return the extracted bytes with container `"ogg"`. If the payload begins with an Ogg Vorbis identification header (`OggS` page containing `\x01vorbis`), `channels` and `sample_rate` are parsed for metadata.
