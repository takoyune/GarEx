"""RealLive OWP obfuscated Ogg audio decoder.

Reference: https://github.com/morkt/GARbro/blob/master/ArcFormats/RealLive/AudioOWP.cs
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

_XOR_KEY = 0x39
_XOR_TABLE = bytes(b ^ _XOR_KEY for b in range(256))
_OWP_SIGNATURE = bytes(b ^ _XOR_KEY for b in b"OggS")  # 0x6A5E5E76 LE
_OGG_MIN_PAGE_HEADER = 27
_VORBIS_ID_MAGIC = b"\x01vorbis"
_VORBIS_ID_MIN_SIZE = 16


def _deobfuscate(data: bytes) -> bytes:
    """XOR-decode RealLive OWP bytes with constant key 0x39."""
    return data.translate(_XOR_TABLE)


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
class OwpAudioDecoder(NativeAudioDecoder):
    """Pure-Python decoder for RealLive engine XOR-obfuscated OGG audio (.owp)."""

    tag: ClassVar[str] = "OWP"
    description: ClassVar[str] = "RealLive engine obfuscated OGG audio"
    extensions: ClassVar[tuple[str, ...]] = (".owp",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the XOR-0x39 'OggS' signature."""
        reader.seek(0)
        return reader.peek(4) == _OWP_SIGNATURE

    def _validate_header(self, reader: BinaryReader) -> None:
        """Validate OWP signature and minimum Ogg page header size."""
        reader.seek(0)
        if reader.length >= 0 and reader.length < 4:
            raise CorruptArchiveError(
                f"OWP stream '{reader.name}' is truncated ({reader.length} bytes)"
            )
        sig = reader.read_exact(4)
        if sig != _OWP_SIGNATURE:
            raise CorruptArchiveError(
                f"Invalid OWP signature in '{reader.name}': {sig.hex()}"
            )
        if reader.length >= 0 and reader.length < _OGG_MIN_PAGE_HEADER:
            raise CorruptArchiveError(
                f"OWP stream '{reader.name}' is shorter than minimum Ogg page header "
                f"({_OGG_MIN_PAGE_HEADER} bytes, got {reader.length})"
            )
        if reader.length > MAX_AUDIO_BYTES:
            raise CorruptArchiveError(
                f"OWP stream '{reader.name}' exceeds {MAX_AUDIO_BYTES} byte limit"
            )

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        """Read OWP audio metadata without decoding the full stream."""
        self._validate_header(reader)
        reader.seek(0)
        preview_len = min(reader.length, 512) if reader.length >= 0 else 512
        decoded_prefix = _deobfuscate(reader.peek(preview_len))
        sample_rate, channels = _parse_vorbis_id_meta(decoded_prefix)
        return AudioMeta(
            format=self.tag,
            container="ogg",
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        """Deobfuscate the entire OWP stream back to standard Ogg bytes."""
        self._validate_header(reader)
        reader.seek(0)
        if reader.length >= 0:
            raw = reader.read_exact(reader.length)
        else:
            raw = reader.read_bytes(MAX_AUDIO_BYTES + 1)
            if len(raw) > MAX_AUDIO_BYTES:
                raise CorruptArchiveError(
                    f"OWP stream '{reader.name}' exceeds {MAX_AUDIO_BYTES} byte limit"
                )
        decoded = _deobfuscate(raw)
        if len(decoded) < _OGG_MIN_PAGE_HEADER:
            raise CorruptArchiveError(
                f"OWP stream '{reader.name}' is shorter than minimum Ogg page header "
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
