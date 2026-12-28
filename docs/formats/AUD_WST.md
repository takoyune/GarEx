# IPAC WST (`.wst`) Audio Format Specification

## Overview

The `WST` format is an MS-ADPCM audio wrapper used by the **IPAC** engine. It stores a 12-byte header prefix followed by 28 bytes (`0x1C`) of MS-ADPCM coefficient data and raw 4-bit stereo ADPCM payload bytes, which the decoder wraps into a standard RIFF/WAVE container.

- **Engine**: IPAC
- **Tag**: `WST`
- **Aliases**: *(none)*
- **Default Extensions**: `.wst`
- **Output Container**: `wav` (MS-ADPCM, `wFormatTag = 2`)
- **Read/Write**: Read-only
- **Upstream Reference**: [GARbro AudioWST.cs](https://github.com/morkt/GARbro/blob/master/ArcFormats/Ipac/AudioWST.cs)

---

## Binary Layout

```text
+------------------------------------------------------------------+
| WST Prefix (0x0C / 12 bytes):                                    |
|   0x00..0x03: magic = "WST2" (uint32 LE 0x32545357)              |
|   0x04..0x0B: reserved / header bytes (8 bytes, skipped)         |
+------------------------------------------------------------------+
| MS-ADPCM Coefficient Data (0x1C / 28 bytes):                     |
|   0x0C..0x27: copied into WAV adpcm_data[4..31] (0x04..0x1F)     |
+------------------------------------------------------------------+
| ADPCM Payload (starting at offset 0x28, to EOF):                 |
|   Raw 4-bit stereo MS-ADPCM sample blocks                        |
+------------------------------------------------------------------+
```

---

## Output RIFF/WAVE Header (`0x4E` / 78 bytes)

| Offset | Size | Field | Value |
|---:|---:|---|---|
| `0x00` | 4 | ChunkID | `"RIFF"` |
| `0x04` | 4 | ChunkSize | `0x4E - 8 + data_length` (uint32 LE) |
| `0x08` | 4 | Format | `"WAVE"` |
| `0x0C` | 4 | Subchunk1ID | `"fmt "` |
| `0x10` | 4 | Subchunk1Size | `0x32` (50, uint32 LE) |
| `0x14` | 2 | AudioFormat | `2` (MS-ADPCM, uint16 LE) |
| `0x16` | 2 | NumChannels | `2` (stereo, uint16 LE) |
| `0x18` | 4 | SampleRate | `0xAC44` (44100 Hz, uint32 LE) |
| `0x1C` | 4 | ByteRate | `0xAC44` (44100 B/s, uint32 LE) |
| `0x20` | 2 | BlockAlign | `0x0800` (2048 bytes, uint16 LE) |
| `0x22` | 2 | BitsPerSample | `4` (uint16 LE) |
| `0x24` | 2 | ExtraSize (`cbSize`) | `0x20` (32 bytes, uint16 LE) |
| `0x26` | 32 | `adpcm_data` | `b"\xF4\x07\x07\x00"` + input bytes `0x0C..0x27` |
| `0x46` | 4 | Subchunk2ID | `"data"` |
| `0x4A` | 4 | Subchunk2Size | `data_length` (uint32 LE) |
| `0x4E` | `data_length` | Data | Raw ADPCM payload from input offset `0x28` |

---

## Parsing & Validation

1. **Signature Check**: Bytes `0x00..0x03` must equal `b"WST2"` (`0x32545357` little-endian). Otherwise raise `CorruptArchiveError`.
2. **ADPCM Table Check**: Seek to offset `0x0C` and read `0x1C` (28) bytes. If fewer than 28 bytes are available (total size `< 0x28`), raise `CorruptArchiveError`.
3. **Size Safety Limit**: Payloads exceeding `MAX_AUDIO_BYTES` (256 MiB) are rejected with `CorruptArchiveError`.
4. **ADPCM Header Synthesis**: Construct the 32-byte `adpcm_data` block with prefix `b"\xF4\x07\x07\x00"` (`wSamplesPerBlock = 0x07F4`, `wNumCoef = 7`) followed by the 28 bytes read from `0x0C..0x27`.
5. **Output**: Standard RIFF/WAVE bytes (`0x4E + data_length`) with `format="WST"`, `container="wav"`, `sample_rate=44100`, `channels=2`, `bits_per_sample=4`.
