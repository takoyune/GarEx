"""Pure-Python decoder for Aoi engine AOG audio format (Ogg/Vorbis wrapper).

Reference: https://github.com/morkt/GARbro/blob/master/ArcFormats/Aoi/AudioAOG.cs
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

_HEADER_SIZE = 0x3C
_SIGNATURE = b"AoiOgg"
_DECODE_MARKER = b"Decode"
_DECODE_MARKER_OFFSET = 0x0C
_OGG_MAGIC = b"OggS"
_OGG_OFFSET_STANDARD = 0x2C
_OGG_OFFSET_DECODE = 0x38
_OGG_PAGE_HEADER_SIZE = 27
_VORBIS_ID_PREFIX = b"\x01vorbis"
_VORBIS_ID_MIN_SIZE = 16


def _resolve_ogg_offset(header: bytes) -> int | None:
    """Return the embedded OggS offset for a 0x3C-byte AOG header, or None."""
    if len(header) < _HEADER_SIZE or header[0:6] != _SIGNATURE:
        return None
    if header[_OGG_OFFSET_STANDARD : _OGG_OFFSET_STANDARD + 4] == _OGG_MAGIC:
        return _OGG_OFFSET_STANDARD
    if (
        header[_DECODE_MARKER_OFFSET : _DECODE_MARKER_OFFSET + 6] == _DECODE_MARKER
        and header[_OGG_OFFSET_DECODE : _OGG_OFFSET_DECODE + 4] == _OGG_MAGIC
    ):
        return _OGG_OFFSET_DECODE
    return None


def _parse_vorbis_id(ogg_data: bytes) -> tuple[int, int]:
    """Extract (channels, sample_rate) from an Ogg Vorbis ID header, or (0, 0)."""
    if len(ogg_data) < _OGG_PAGE_HEADER_SIZE or ogg_data[0:4] != _OGG_MAGIC:
        return (0, 0)
    page_segments = ogg_data[26]
    packet_offset = _OGG_PAGE_HEADER_SIZE + page_segments
    if len(ogg_data) < packet_offset + _VORBIS_ID_MIN_SIZE:
        return (0, 0)
    if ogg_data[packet_offset : packet_offset + 7] != _VORBIS_ID_PREFIX:
        return (0, 0)
    channels = ogg_data[packet_offset + 11]
    sample_rate = struct.unpack_from("<I", ogg_data, packet_offset + 12)[0]
    return (channels, sample_rate)


def _read_header_and_offset(reader: BinaryReader) -> tuple[bytes, int]:
    """Validate the AOG header and return (header_bytes, ogg_offset)."""
    reader.seek(0)
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"AOG stream too short: expected at least {_HEADER_SIZE} bytes, got {reader.length}"
        )
    header = reader.read_bytes(_HEADER_SIZE)
    if header[0:6] != _SIGNATURE:
        raise CorruptArchiveError("Invalid AOG signature: expected 'AoiOgg'")
    ogg_offset = _resolve_ogg_offset(header)
    if ogg_offset is None:
        raise CorruptArchiveError("Invalid AOG header: missing 'OggS' stream marker")
    return (header, ogg_offset)


@register_audio_decoder
class AoiAogDecoder(NativeAudioDecoder):
    """Unwraps Aoi engine `.aog` streams to their embedded Ogg container."""

    tag: ClassVar[str] = "AOG"
    kind: ClassVar[str] = "audio"
    description: ClassVar[str] = "Aoi engine audio format"
    extensions: ClassVar[tuple[str, ...]] = ("aog",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        reader.seek(0)
        header = reader.peek(_HEADER_SIZE)
        return _resolve_ogg_offset(header) is not None

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        _header, ogg_offset = _read_header_and_offset(reader)
        reader.seek(ogg_offset)
        probe_bytes = reader.peek(27 + 255 + _VORBIS_ID_MIN_SIZE)
        channels, sample_rate = _parse_vorbis_id(probe_bytes)
        return AudioMeta(
            format=self.tag,
            container="ogg",
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        _header, ogg_offset = _read_header_and_offset(reader)
        if reader.length < 0:
            raise CorruptArchiveError("AOG decoder requires a seekable stream")
        payload_size = reader.length - ogg_offset
        if payload_size > MAX_AUDIO_BYTES:
            raise CorruptArchiveError(
                f"AOG payload size {payload_size} exceeds {MAX_AUDIO_BYTES} byte limit"
            )
        reader.seek(ogg_offset)
        ogg_data = reader.read_bytes(payload_size)
        channels, sample_rate = _parse_vorbis_id(ogg_data)
        return DecodedAudio(
            format=self.tag,
            container="ogg",
            data=ogg_data,
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )
