"""Pure-Python native decoder for TamaSoft ESD audio files.

Canonical upstream reference:
- https://github.com/morkt/GARbro/blob/master/ArcFormats/TamaSoft/AudioESD.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.audio_base import (
    MAX_AUDIO_BYTES,
    AudioMeta,
    DecodedAudio,
    NativeAudioDecoder,
    encode_wav_pcm,
    register_audio_decoder,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

_SIGNATURE = b"ESD "  # 0x20445345 LE
_HEADER_SIZE = 0x20
_SAMPLE_RATE_OFFSET = 0x08
_BITS_PER_SAMPLE_OFFSET = 0x0C
_CHANNELS_OFFSET = 0x10
_VALID_BITS_PER_SAMPLE = (8, 16, 24, 32)
_READ_CHUNK_SIZE = 65536


def _parse_header(reader: BinaryReader) -> tuple[int, int, int]:
    """Validate the 32-byte ESD header and return (sample_rate, channels, bits_per_sample)."""
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"TamaSoft ESD stream '{reader.name}' is truncated ({reader.length} bytes, expected >= {_HEADER_SIZE})"
        )
    reader.seek(0)
    header = reader.read(_HEADER_SIZE)
    if header[:4] != _SIGNATURE:
        raise CorruptArchiveError(
            f"Invalid TamaSoft ESD signature in '{reader.name}': expected {_SIGNATURE!r}, got {header[:4]!r}"
        )
    (sample_rate,) = struct.unpack_from("<I", header, _SAMPLE_RATE_OFFSET)
    (bits_per_sample,) = struct.unpack_from("<H", header, _BITS_PER_SAMPLE_OFFSET)
    (channels,) = struct.unpack_from("<H", header, _CHANNELS_OFFSET)
    if sample_rate <= 0 or channels <= 0 or bits_per_sample not in _VALID_BITS_PER_SAMPLE:
        raise CorruptArchiveError(
            f"Invalid TamaSoft ESD PCM parameters in '{reader.name}': "
            f"rate={sample_rate}, ch={channels}, bits={bits_per_sample}"
        )
    return sample_rate, channels, bits_per_sample


def _read_pcm_payload(reader: BinaryReader) -> bytes:
    """Read raw PCM payload starting at offset 0x20 with MAX_AUDIO_BYTES guard."""
    if reader.length >= 0:
        payload_size = reader.length - _HEADER_SIZE
        if payload_size > MAX_AUDIO_BYTES:
            raise CorruptArchiveError(
                f"TamaSoft ESD payload in '{reader.name}' exceeds {MAX_AUDIO_BYTES} byte limit"
            )
        reader.seek(_HEADER_SIZE)
        return reader.read(payload_size)

    reader.seek(_HEADER_SIZE)
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = reader._stream.read(_READ_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_AUDIO_BYTES:
            raise CorruptArchiveError(
                f"TamaSoft ESD payload in '{reader.name}' exceeds {MAX_AUDIO_BYTES} byte limit"
            )
        chunks.append(chunk)
    return b"".join(chunks)


@register_audio_decoder
class TamaSoftEsdDecoder(NativeAudioDecoder):
    """Decoder for TamaSoft ADV system ESD raw PCM audio files."""

    tag: ClassVar[str] = "ESD"
    description: ClassVar[str] = "TamaSoft ADV system audio"
    extensions: ClassVar[tuple[str, ...]] = ("esd",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if stream starts with 'ESD ' and has a valid 32-byte PCM header."""
        try:
            _parse_header(reader)
        except CorruptArchiveError:
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        """Read audio metadata from a TamaSoft ESD header."""
        sample_rate, channels, bits_per_sample = _parse_header(reader)
        duration_seconds: float | None = None
        if reader.length >= 0:
            pcm_size = reader.length - _HEADER_SIZE
            byte_rate = sample_rate * channels * (bits_per_sample // 8)
            duration_seconds = pcm_size / byte_rate
        return AudioMeta(
            format=self.tag,
            container="wav",
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=bits_per_sample,
            duration_seconds=duration_seconds,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        """Wrap the raw little-endian PCM payload from offset 0x20 into a RIFF/WAVE container."""
        sample_rate, channels, bits_per_sample = _parse_header(reader)
        pcm_data = _read_pcm_payload(reader)
        wav_data = encode_wav_pcm(
            pcm_data,
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=bits_per_sample,
        )
        return DecodedAudio(
            format=self.tag,
            container="wav",
            data=wav_data,
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=bits_per_sample,
        )
