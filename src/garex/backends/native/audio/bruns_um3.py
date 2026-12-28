"""Bruns UltraMarine3 UM3 encrypted Ogg audio decoder.

Reference: https://github.com/morkt/GARbro/blob/master/ArcFormats/Bruns/AudioUM3.cs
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

_XOR_KEY = 0xFF
_XOR_LIMIT = 0x800
_XOR_TABLE = bytes(b ^ _XOR_KEY for b in range(256))
_UM3_SIGNATURE = bytes(b ^ _XOR_KEY for b in b"OggS")  # 0xAC9898B0 LE (~'OggS')
_OGG_MIN_PAGE_HEADER = 27
_VORBIS_ID_MAGIC = b"\x01vorbis"
_VORBIS_ID_MIN_SIZE = 16


def _decrypt_um3(data: bytes) -> bytes:
    """XOR-decode the first 0x800 bytes of a UM3 stream with 0xFF."""
    if len(data) <= _XOR_LIMIT:
        return data.translate(_XOR_TABLE)
    return data[:_XOR_LIMIT].translate(_XOR_TABLE) + data[_XOR_LIMIT:]


def _parse_vorbis_id_meta(decoded_prefix: bytes) -> tuple[int, int]:
    """Extract (sample_rate, channels) from the first Ogg Vorbis ID page, or (0, 0)."""
    if len(decoded_prefix) < _OGG_MIN_PAGE_HEADER:
        return 0, 0
    if decoded_prefix[:4] != b"OggS":
        return 0, 0
    num_segments = decoded_prefix[26]
    header_end = _OGG_MIN_PAGE_HEADER + num_segments
    if len(decoded_prefix) < header_end:
        return 0, 0
    payload = decoded_prefix[header_end:]
    if len(payload) < _VORBIS_ID_MIN_SIZE or payload[:7] != _VORBIS_ID_MAGIC:
        return 0, 0
    channels = payload[11]
    (sample_rate,) = struct.unpack_from("<I", payload, 12)
    return sample_rate, channels


@register_audio_decoder
class Um3AudioDecoder(NativeAudioDecoder):
    """Pure-Python decoder for Bruns UltraMarine3 encrypted OGG audio (.um3)."""

    tag: ClassVar[str] = "UM3"
    description: ClassVar[str] = "UltraMarine3 audio format (Ogg/Vorbis)"
    extensions: ClassVar[tuple[str, ...]] = (".um3",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the bitwise-inverted 'OggS' signature."""
        reader.seek(0)
        return reader.peek(4) == _UM3_SIGNATURE

    def _validate_header(self, reader: BinaryReader) -> None:
        """Validate UM3 signature and minimum Ogg page header size."""
        reader.seek(0)
        if reader.length >= 0 and reader.length < 4:
            raise CorruptArchiveError(
                f"UM3 stream '{reader.name}' is truncated ({reader.length} bytes)"
            )
        sig = reader.read_exact(4)
        if sig != _UM3_SIGNATURE:
            raise CorruptArchiveError(
                f"Invalid UM3 signature in '{reader.name}': {sig.hex()}"
            )
        if reader.length >= 0 and reader.length < _OGG_MIN_PAGE_HEADER:
            raise CorruptArchiveError(
                f"UM3 stream '{reader.name}' is shorter than minimum Ogg page header "
                f"({_OGG_MIN_PAGE_HEADER} bytes, got {reader.length})"
            )
        if reader.length > MAX_AUDIO_BYTES:
            raise CorruptArchiveError(
                f"UM3 stream '{reader.name}' exceeds {MAX_AUDIO_BYTES} byte limit"
            )

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        """Read UM3 audio metadata without decoding the full stream."""
        self._validate_header(reader)
        reader.seek(0)
        preview_len = min(reader.length, 512) if reader.length >= 0 else 512
        decoded_prefix = _decrypt_um3(reader.peek(preview_len))
        sample_rate, channels = _parse_vorbis_id_meta(decoded_prefix)
        return AudioMeta(
            format=self.tag,
            container="ogg",
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        """Decrypt the UM3 stream back to standard Ogg bytes."""
        self._validate_header(reader)
        reader.seek(0)
        if reader.length >= 0:
            raw = reader.read_exact(reader.length)
        else:
            raw = reader.read_bytes(MAX_AUDIO_BYTES + 1)
            if len(raw) > MAX_AUDIO_BYTES:
                raise CorruptArchiveError(
                    f"UM3 stream '{reader.name}' exceeds {MAX_AUDIO_BYTES} byte limit"
                )
        decoded = _decrypt_um3(raw)
        if len(decoded) < _OGG_MIN_PAGE_HEADER:
            raise CorruptArchiveError(
                f"UM3 stream '{reader.name}' is shorter than minimum Ogg page header "
                f"({_OGG_MIN_PAGE_HEADER} bytes, got {len(decoded)})"
            )
        sample_rate, channels = _parse_vorbis_id_meta(decoded[:512])
        return DecodedAudio(
            format=self.tag,
            container="ogg",
            data=decoded,
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )
