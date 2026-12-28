"""MicroVision IKM (.ikm) audio decoder (Pure Python).

Canonical upstream reference:
- https://github.com/morkt/GARbro/blob/master/ArcFormats/MicroVision/AudioIKM.cs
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

_IKM_MAGIC = b"IKM\x00"  # 0x004D4B49 little-endian
_IKM_HEADER_SIZE = 0x40
_IKM_LENGTH_OFFSET = 0x24
_OGG_MAGIC = b"OggS"
_VORBIS_ID_HEADER = b"\x01vorbis"
_OGG_PAGE_HEADER_SIZE = 27
_VORBIS_ID_MIN_SIZE = 16


def _parse_ogg_vorbis_id(reader: BinaryReader, ogg_offset: int, ogg_length: int) -> tuple[int, int]:
    """Read (sample_rate, channels) from the first Ogg Vorbis ID header, if present."""
    if ogg_length < _OGG_PAGE_HEADER_SIZE:
        return 0, 0
    reader.seek(ogg_offset)
    page_header = reader.read(_OGG_PAGE_HEADER_SIZE)
    if page_header[:4] != _OGG_MAGIC:
        return 0, 0
    page_segments = page_header[26]
    if ogg_length < _OGG_PAGE_HEADER_SIZE + page_segments:
        return 0, 0
    lacing = reader.read(page_segments)
    packet_size = sum(lacing)
    if packet_size < _VORBIS_ID_MIN_SIZE:
        return 0, 0
    if ogg_length < _OGG_PAGE_HEADER_SIZE + page_segments + _VORBIS_ID_MIN_SIZE:
        return 0, 0
    vorbis_head = reader.read(_VORBIS_ID_MIN_SIZE)
    if vorbis_head[:7] != _VORBIS_ID_HEADER:
        return 0, 0
    version, channels, sample_rate = struct.unpack_from("<IBI", vorbis_head, 7)
    if version != 0 or channels == 0 or sample_rate == 0:
        return 0, 0
    return sample_rate, channels


def _parse_ikm_bounds(reader: BinaryReader) -> tuple[int, int]:
    """Validate IKM header and return (ogg_offset, ogg_length)."""
    total_length = reader.length
    if total_length < 0:
        raise CorruptArchiveError(
            f"MicroVision IKM stream '{reader.name}' must be seekable with known length"
        )
    if total_length < _IKM_HEADER_SIZE:
        raise CorruptArchiveError(
            f"MicroVision IKM stream '{reader.name}' is truncated ({total_length} bytes)"
        )

    reader.seek(0)
    header = reader.read(_IKM_HEADER_SIZE)
    magic = header[:4]
    if magic != _IKM_MAGIC:
        raise CorruptArchiveError(
            f"Invalid MicroVision IKM signature in '{reader.name}': {magic!r}"
        )

    (ogg_length,) = struct.unpack_from("<I", header, _IKM_LENGTH_OFFSET)
    if ogg_length == 0:
        raise CorruptArchiveError(
            f"Invalid zero Ogg payload length in MicroVision IKM stream '{reader.name}'"
        )
    if ogg_length > MAX_AUDIO_BYTES:
        raise CorruptArchiveError(
            f"MicroVision IKM Ogg payload ({ogg_length} bytes) exceeds limit ({MAX_AUDIO_BYTES})"
        )
    if ogg_length > total_length - _IKM_HEADER_SIZE:
        raise CorruptArchiveError(
            f"MicroVision IKM Ogg payload length ({ogg_length}) exceeds available data "
            f"({total_length - _IKM_HEADER_SIZE}) in '{reader.name}'"
        )

    ogg_offset = total_length - ogg_length
    reader.seek(ogg_offset)
    if ogg_length < len(_OGG_MAGIC) or reader.read(len(_OGG_MAGIC)) != _OGG_MAGIC:
        raise CorruptArchiveError(
            f"Embedded payload in MicroVision IKM stream '{reader.name}' is not a valid Ogg stream"
        )
    return ogg_offset, ogg_length


@register_audio_decoder
class IkmAudioDecoder(NativeAudioDecoder):
    """MicroVision IKM audio wrapper containing a trailing Ogg Vorbis stream."""

    tag: ClassVar[str] = "IKM"
    kind: ClassVar[str] = "audio"
    description: ClassVar[str] = "MicroVision audio format (Ogg/vorbis)"
    extensions: ClassVar[tuple[str, ...]] = (".ikm",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        total_length = reader.length
        if total_length < _IKM_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.read(_IKM_HEADER_SIZE)
        if header[:4] != _IKM_MAGIC:
            return False
        (ogg_length,) = struct.unpack_from("<I", header, _IKM_LENGTH_OFFSET)
        if ogg_length < len(_OGG_MAGIC) or ogg_length > MAX_AUDIO_BYTES:
            return False
        if ogg_length > total_length - _IKM_HEADER_SIZE:
            return False
        reader.seek(total_length - ogg_length)
        return reader.read(len(_OGG_MAGIC)) == _OGG_MAGIC

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        ogg_offset, ogg_length = _parse_ikm_bounds(reader)
        sample_rate, channels = _parse_ogg_vorbis_id(reader, ogg_offset, ogg_length)
        return AudioMeta(
            format=self.tag,
            container="ogg",
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        ogg_offset, ogg_length = _parse_ikm_bounds(reader)
        sample_rate, channels = _parse_ogg_vorbis_id(reader, ogg_offset, ogg_length)
        reader.seek(ogg_offset)
        ogg_data = reader.read(ogg_length)
        return DecodedAudio(
            format=self.tag,
            container="ogg",
            data=ogg_data,
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )
