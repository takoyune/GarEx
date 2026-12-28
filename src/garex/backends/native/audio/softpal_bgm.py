"""Pure-Python native decoder for Softpal BGM (BGM/SOFTPAL) audio files.

Unwraps the 12-byte Softpal BGM loop-timing header to expose the embedded
Ogg/Vorbis stream.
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

_SIGNATURE = b"BGM "  # 0x204D4742 LE
_OGG_MAGIC = b"OggS"
_HEADER_CHECK_SIZE = 0x10
_OGG_OFFSET = 0x0C
_VORBIS_ID_PREFIX = b"\x01vorbis"
_VORBIS_PROBE_SIZE = 256


def _validate_header(reader: BinaryReader) -> bytes:
    """Seek to 0 and validate the 16-byte BGM/SOFTPAL header."""
    reader.seek(0)
    header = reader.read(_HEADER_CHECK_SIZE)
    if header[:4] != _SIGNATURE:
        raise CorruptArchiveError(
            f"Invalid BGM/SOFTPAL signature in '{reader.name}': expected {_SIGNATURE!r}, got {header[:4]!r}"
        )
    if header[_OGG_OFFSET:_HEADER_CHECK_SIZE] != _OGG_MAGIC:
        raise CorruptArchiveError(
            f"Invalid BGM/SOFTPAL Ogg magic at offset 0x0C in '{reader.name}': "
            f"expected {_OGG_MAGIC!r}, got {header[_OGG_OFFSET:_HEADER_CHECK_SIZE]!r}"
        )
    return header


def _parse_vorbis_id(ogg_prefix: bytes) -> tuple[int, int]:
    """Extract (sample_rate, channels) from the first Ogg Vorbis ID page, if present."""
    if len(ogg_prefix) < 28 or ogg_prefix[:4] != _OGG_MAGIC:
        return (0, 0)
    page_segments = ogg_prefix[26]
    payload_offset = 27 + page_segments
    if len(ogg_prefix) < payload_offset + 16:
        return (0, 0)
    packet = ogg_prefix[payload_offset:]
    if not packet.startswith(_VORBIS_ID_PREFIX):
        return (0, 0)
    channels = packet[11]
    sample_rate = struct.unpack_from("<I", packet, 12)[0]
    return (sample_rate, channels)


@register_audio_decoder
class SoftpalBgmDecoder(NativeAudioDecoder):
    """Decoder for Softpal BGM containers wrapping Ogg/Vorbis audio."""

    tag: ClassVar[str] = "BGM/SOFTPAL"
    description: ClassVar[str] = "Softpal BGM format (Ogg/Vorbis)"
    extensions: ClassVar[tuple[str, ...]] = ("ogg",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if stream starts with 'BGM ' and has 'OggS' at offset 0x0C."""
        if reader.length >= 0 and reader.length < _HEADER_CHECK_SIZE:
            return False
        try:
            reader.seek(0)
            header = reader.read(_HEADER_CHECK_SIZE)
        except CorruptArchiveError:
            return False
        return header[:4] == _SIGNATURE and header[_OGG_OFFSET:_HEADER_CHECK_SIZE] == _OGG_MAGIC

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        """Read metadata from a BGM/SOFTPAL stream without reading the full payload."""
        _validate_header(reader)
        reader.seek(_OGG_OFFSET)
        if reader.length >= 0:
            probe_len = min(_VORBIS_PROBE_SIZE, reader.length - _OGG_OFFSET)
        else:
            probe_len = _VORBIS_PROBE_SIZE
        try:
            ogg_prefix = reader.read(probe_len)
        except CorruptArchiveError:
            ogg_prefix = _OGG_MAGIC
        sample_rate, channels = _parse_vorbis_id(ogg_prefix)
        return AudioMeta(
            format=self.tag,
            container="ogg",
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
            duration_seconds=None,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        """Strip the 12-byte Softpal BGM header and return the embedded Ogg stream."""
        _validate_header(reader)
        if reader.length >= 0:
            payload_size = reader.length - _OGG_OFFSET
            if payload_size > MAX_AUDIO_BYTES:
                raise CorruptArchiveError(
                    f"BGM/SOFTPAL payload in '{reader.name}' exceeds {MAX_AUDIO_BYTES} byte limit"
                )
            reader.seek(_OGG_OFFSET)
            ogg_data = reader.read(payload_size)
        else:
            reader.seek(_OGG_OFFSET)
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = reader._stream.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_AUDIO_BYTES:
                    raise CorruptArchiveError(
                        f"BGM/SOFTPAL payload in '{reader.name}' exceeds {MAX_AUDIO_BYTES} byte limit"
                    )
                chunks.append(chunk)
            ogg_data = b"".join(chunks)

        sample_rate, channels = _parse_vorbis_id(ogg_data[:_VORBIS_PROBE_SIZE])
        return DecodedAudio(
            format=self.tag,
            container="ogg",
            data=ogg_data,
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )
