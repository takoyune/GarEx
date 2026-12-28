"""Pure-Python native decoder for IPAC WST (`.wst`) ADPCM audio streams.

A WST file starts with ``b"WST2"`` (uint32 LE ``0x32545357``), skips 8 bytes,
stores 28 (``0x1C``) bytes of MS-ADPCM coefficient data at offset ``0x0C``, and
places raw 4-bit stereo MS-ADPCM blocks from offset ``0x28`` to EOF. Decoding
wraps the stream in a standard RIFF/WAVE MS-ADPCM container.

Reference: https://github.com/morkt/GARbro/blob/master/ArcFormats/Ipac/AudioWST.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.audio_base import (
    MAX_AUDIO_BYTES,
    AudioMeta,
    DecodedAudio,
    NativeAudioDecoder,
    register_audio_decoder,
)
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

WST_MAGIC = b"WST2"  # 0x32545357 little-endian
WST_ADPCM_OFFSET = 12
WST_ADPCM_READ_SIZE = 0x1C
WST_PAYLOAD_OFFSET = WST_ADPCM_OFFSET + WST_ADPCM_READ_SIZE  # 0x28

_WAV_HEADER_SIZE = 0x4E
_WAV_FMT_SIZE = 0x32
_WAV_FORMAT_ADPCM = 2
_WAV_CHANNELS = 2
_WAV_SAMPLE_RATE = 0xAC44  # 44100 Hz
_WAV_BYTE_RATE = 0xAC44
_WAV_BLOCK_ALIGN = 0x0800
_WAV_BITS_PER_SAMPLE = 4
_WAV_EXTRA_SIZE = 0x20
_ADPCM_PREFIX = bytes((0xF4, 0x07, 0x07, 0x00))


def _validate_and_read_adpcm_data(reader: BinaryReader) -> bytes:
    """Validate WST2 signature and return the 32-byte WAV ADPCM extra block."""
    reader.seek(0)
    magic = reader.read(len(WST_MAGIC))
    if magic != WST_MAGIC:
        raise CorruptArchiveError(
            f"Invalid WST signature in '{reader.name}': expected {WST_MAGIC!r}, got {magic!r}"
        )
    reader.seek(WST_ADPCM_OFFSET)
    adpcm_tail = reader.read(WST_ADPCM_READ_SIZE)
    if len(adpcm_tail) != WST_ADPCM_READ_SIZE:
        raise CorruptArchiveError(
            f"Truncated WST ADPCM header in '{reader.name}': "
            f"expected {WST_ADPCM_READ_SIZE} bytes at offset {WST_ADPCM_OFFSET}, "
            f"got {len(adpcm_tail)}"
        )
    return _ADPCM_PREFIX + adpcm_tail


def _check_payload_size(reader: BinaryReader) -> int:
    """Validate remaining payload size and enforce MAX_AUDIO_BYTES."""
    remaining = reader.remaining()
    if remaining < 0:
        raise CorruptArchiveError(
            f"Cannot determine WST payload size for non-seekable stream '{reader.name}'"
        )
    if remaining > MAX_AUDIO_BYTES:
        raise CorruptArchiveError(
            f"WST payload exceeds {MAX_AUDIO_BYTES} byte limit in '{reader.name}'"
        )
    return remaining


def _build_wav(adpcm_data: bytes, payload: bytes) -> bytes:
    """Build the RIFF/WAVE MS-ADPCM container matching AudioWST.cs."""
    data_length = len(payload)
    total_size = _WAV_HEADER_SIZE - 8 + data_length
    wav_prefix = struct.pack(
        "<4sI4s4sIHHIIHHH",
        b"RIFF",
        total_size,
        b"WAVE",
        b"fmt ",
        _WAV_FMT_SIZE,
        _WAV_FORMAT_ADPCM,
        _WAV_CHANNELS,
        _WAV_SAMPLE_RATE,
        _WAV_BYTE_RATE,
        _WAV_BLOCK_ALIGN,
        _WAV_BITS_PER_SAMPLE,
        _WAV_EXTRA_SIZE,
    )
    data_header = struct.pack("<4sI", b"data", data_length)
    return wav_prefix + adpcm_data + data_header + payload


@register_audio_decoder
class IpacWstDecoder(NativeAudioDecoder):
    """Wraps IPAC WST ADPCM audio files in standard RIFF/WAVE containers."""

    tag: ClassVar[str] = "WST"
    kind: ClassVar[str] = "audio"
    description: ClassVar[str] = "IPAC ADPCM audio format"
    extensions: ClassVar[tuple[str, ...]] = ("wst",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        reader.seek(0)
        return reader.peek(4) == WST_MAGIC

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        _validate_and_read_adpcm_data(reader)
        _check_payload_size(reader)
        return AudioMeta(
            format=self.tag,
            container="wav",
            sample_rate=_WAV_SAMPLE_RATE,
            channels=_WAV_CHANNELS,
            bits_per_sample=_WAV_BITS_PER_SAMPLE,
            duration_seconds=None,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        adpcm_data = _validate_and_read_adpcm_data(reader)
        data_length = _check_payload_size(reader)
        payload = reader.read(data_length)
        if len(payload) != data_length:
            raise CorruptArchiveError(
                f"Truncated WST payload in '{reader.name}': "
                f"expected {data_length} bytes, got {len(payload)}"
            )
        wav_bytes = _build_wav(adpcm_data, payload)
        return DecodedAudio(
            format=self.tag,
            container="wav",
            data=wav_bytes,
            sample_rate=_WAV_SAMPLE_RATE,
            channels=_WAV_CHANNELS,
            bits_per_sample=_WAV_BITS_PER_SAMPLE,
        )
