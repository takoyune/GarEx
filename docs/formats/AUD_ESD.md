# ESD Audio Format Specification

- **Tag:** `ESD`
- **Description:** TamaSoft ADV system audio
- **Extensions:** `.esd`
- **Container Output:** `wav` (raw PCM wrapped in a standard RIFF/WAVE header)
- **Reference:** https://github.com/morkt/GARbro/blob/master/ArcFormats/TamaSoft/AudioESD.cs

## Binary Layout

Little-endian, fixed 32-byte (`0x20`) header followed immediately by uncompressed raw PCM sample data:

| Offset | Size | Type | Field | Value / Description |
| :--- | :--- | :--- | :--- | :--- |
| `0x00` | 4 | ASCII | `Signature` | `"ESD "` (`0x20445345` LE) |
| `0x04` | 4 | bytes | `Reserved0` | Unused by reference decoder |
| `0x08` | 4 | `uint32` | `SamplesPerSecond` | Audio sample rate in Hz |
| `0x0C` | 2 | `uint16` | `BitsPerSample` | PCM bit depth (8, 16, 24, or 32) |
| `0x0E` | 2 | bytes | `Reserved1` | Unused by reference decoder |
| `0x10` | 2 | `uint16` | `Channels` | Number of audio channels |
| `0x12` | 14 | bytes | `Reserved2` | Unused by reference decoder |
| `0x20` | `EOF - 0x20` | bytes | `PcmData` | Raw little-endian PCM audio payload (`FormatTag = 1`) |

Derived wave format fields:

- `BlockAlign = Channels * (BitsPerSample / 8)`
- `AverageBytesPerSecond = SamplesPerSecond * BlockAlign`

## Detection & Validation

1. The stream must be at least 32 bytes (`0x20`) long.
2. Bytes `[0x00:0x04]` must equal `b"ESD "` (`0x20445345` LE).
3. `SamplesPerSecond > 0`, `Channels > 0`, and `BitsPerSample` must be one of `8`, `16`, `24`, or `32`.

Streams failing any check are rejected (`probe()` returns `False`; `read_meta()` and `decode()` raise `CorruptArchiveError`).

## Decoding

1. Validate the 32-byte (`0x20`) header and extract `SamplesPerSecond`, `BitsPerSample`, and `Channels`.
2. Enforce the `MAX_AUDIO_BYTES` (256 MiB) safety limit on the raw PCM payload length.
3. Read the raw PCM bytes starting at offset `0x20` to EOF.
4. Wrap the PCM bytes in a standard RIFF/WAVE header (`container="wav"`) using `encode_wav_pcm`.
5. Return `AudioMeta` / `DecodedAudio` with `format="ESD"`, `container="wav"`, `sample_rate`, `channels`, and `bits_per_sample`. When stream length is known, `read_meta()` computes `duration_seconds = (length - 0x20) / (sample_rate * channels * (bits_per_sample // 8))`.
