# BGM/SOFTPAL Audio Format Specification

- **Tag:** `BGM/SOFTPAL`
- **Description:** Softpal BGM format (Ogg/Vorbis)
- **Extensions:** `.ogg`
- **Container Output:** `ogg` (unwrapped Ogg/Vorbis stream)
- **Reference:** https://github.com/morkt/GARbro/blob/master/ArcFormats/Softpal/AudioBGM.cs

## Binary Layout

Little-endian, fixed 12-byte wrapper header followed immediately by an Ogg/Vorbis stream:

| Offset | Size | Field | Value / Description |
| :--- | :--- | :--- | :--- |
| `0x00` | 4 | `Signature` | ASCII `"BGM "` (`0x204D4742` LE) |
| `0x04` | 8 | `LoopTiming` | Music loop timing header bytes (opaque in reference decoder) |
| `0x0C` | 4 | `OggMagic` | ASCII `"OggS"` — start of embedded Ogg stream |
| `0x0C` | `EOF - 0x0C` | `Payload` | Raw Ogg/Vorbis stream bytes |

## Detection & Validation

1. The stream must be at least 16 bytes long (`0x10` header read).
2. Bytes `[0x00:0x04]` must equal `b"BGM "` (`0x204D4742` LE).
3. Bytes `[0x0C:0x10]` must equal `b"OggS"`.

Streams failing any check are rejected (`probe()` returns `False`; `read_meta()` and `decode()` raise `CorruptArchiveError`).

## Decoding

1. Validate the 16-byte header.
2. Enforce the `MAX_AUDIO_BYTES` (256 MiB) safety limit on the embedded payload length.
3. Strip the 12-byte (`0x0C`) header and return the remaining bytes verbatim as `container="ogg"`.
4. If the initial Ogg page contains a Vorbis identification packet (`\x01vorbis`), `channels` and `sample_rate` are extracted into `AudioMeta` / `DecodedAudio`; otherwise both default to `0`.
