"""SYSD DWV PCM audio decoder.

Reference: https://github.com/morkt/GARbro/blob/master/ArcFormats/SysD/AudioDWV.cs
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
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

_DWV_SIGNATURE = b"DW"
_DWV_HEADER_SIZE = 0x1C
_PCM_FORMAT_TAG = 1
_VALID_BITS_PER_SAMPLE = (8, 16, 24, 32)


@dataclass(frozen=True)
class _DwvHeader:
    format_tag: int
    channels: int
    sample_rate: int
    byte_rate: int
    block_align: int
    bits_per_sample: int
    pcm_size: int


def _parse_dwv_header(reader: BinaryReader) -> _DwvHeader:
    """Validate and parse the 28-byte SYSD DWV header."""
    total_length = reader.length
    if total_length < 0:
        raise CorruptArchiveError(
            f"DWV stream '{reader.name}' must be seekable with known length"
        )
    if total_length < _DWV_HEADER_SIZE:
        raise CorruptArchiveError(
            f"DWV stream '{reader.name}' is truncated ({total_length} bytes)"
        )

    reader.seek(0)
    header = reader.read_exact(_DWV_HEADER_SIZE)
    if header[:2] != _DWV_SIGNATURE:
        raise CorruptArchiveError(
            f"Invalid DWV signature in '{reader.name}': {header[:2]!r}"
        )

    (declared_size,) = struct.unpack_from("<I", header, 0x04)
    if declared_size != total_length:
        raise CorruptArchiveError(
            f"DWV size mismatch in '{reader.name}': header declares {declared_size} "
            f"bytes, stream has {total_length} bytes"
        )

    format_tag, channels, sample_rate, byte_rate, block_align = struct.unpack_from(
        "<HHIIH", header, 0x08
    )
    (pcm_size,) = struct.unpack_from("<I", header, 0x18)

    if format_tag != _PCM_FORMAT_TAG:
        raise CorruptArchiveError(
            f"Unsupported DWV format tag in '{reader.name}': {format_tag}"
        )
    if channels <= 0 or sample_rate <= 0:
        raise CorruptArchiveError(
            f"Invalid DWV wave parameters in '{reader.name}': "
            f"rate={sample_rate}, channels={channels}"
        )

    bits_per_sample = (byte_rate * 8) // sample_rate // channels
    if bits_per_sample not in _VALID_BITS_PER_SAMPLE:
        raise CorruptArchiveError(
            f"Invalid DWV bits per sample in '{reader.name}': {bits_per_sample}"
        )

    if pcm_size > MAX_AUDIO_BYTES:
        raise CorruptArchiveError(
            f"DWV PCM payload ({pcm_size} bytes) exceeds {MAX_AUDIO_BYTES} byte limit"
        )
    if _DWV_HEADER_SIZE + pcm_size > total_length:
        raise CorruptArchiveError(
            f"DWV stream '{reader.name}' is truncated: PCM payload needs "
            f"{pcm_size} bytes, only {total_length - _DWV_HEADER_SIZE} available"
        )

    return _DwvHeader(
        format_tag=format_tag,
        channels=channels,
        sample_rate=sample_rate,
        byte_rate=byte_rate,
        block_align=block_align,
        bits_per_sample=bits_per_sample,
        pcm_size=pcm_size,
    )


@register_audio_decoder
class DwvAudioDecoder(NativeAudioDecoder):
    """Pure-Python decoder for SYSD engine PCM audio (.dwv)."""

    tag: ClassVar[str] = "DWV"
    kind: ClassVar[str] = "audio"
    description: ClassVar[str] = "SYSD engine PCM audio"
    extensions: ClassVar[tuple[str, ...]] = (".dwv",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with 'DW' and matches declared length."""
        if reader.length < _DWV_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_DWV_HEADER_SIZE)
        if len(header) < _DWV_HEADER_SIZE or header[:2] != _DWV_SIGNATURE:
            return False
        (declared_size,) = struct.unpack_from("<I", header, 0x04)
        return declared_size == reader.length

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        """Read DWV audio metadata without decoding the PCM payload."""
        hdr = _parse_dwv_header(reader)
        duration = hdr.pcm_size / hdr.byte_rate if hdr.byte_rate > 0 else None
        return AudioMeta(
            format=self.tag,
            container="wav",
            sample_rate=hdr.sample_rate,
            channels=hdr.channels,
            bits_per_sample=hdr.bits_per_sample,
            duration_seconds=duration,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        """Decode DWV stream into a standard RIFF/WAVE PCM container."""
        hdr = _parse_dwv_header(reader)
        reader.seek(_DWV_HEADER_SIZE)
        pcm_data = reader.read_exact(hdr.pcm_size)
        wav_data = encode_wav_pcm(
            pcm_data,
            sample_rate=hdr.sample_rate,
            channels=hdr.channels,
            bits_per_sample=hdr.bits_per_sample,
        )
        return DecodedAudio(
            format=self.tag,
            container="wav",
            data=wav_data,
            sample_rate=hdr.sample_rate,
            channels=hdr.channels,
            bits_per_sample=hdr.bits_per_sample,
        )
