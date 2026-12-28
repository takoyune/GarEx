"""Pure-Python native decoder for ShiinaRio OGV (`.ogv`) audio streams.

An OGV file wraps a standard Ogg/Vorbis bitstream behind a `OGV\\0` signature,
a skipped `fmt ` chunk at offset `0x0C`, and a `data` chunk header.

Reference: https://github.com/morkt/GARbro/blob/master/ArcFormats/ShiinaRio/AudioOGV.cs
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

OGV_MAGIC = b"OGV\x00"  # 0x0056474F little-endian
_FMT_OFFSET = 0x0C
_CHUNK_HEADER_SIZE = 8
_FMT_TAG = b"fmt "
_DATA_TAG = b"data"
_MIN_HEADER_SIZE = _FMT_OFFSET + _CHUNK_HEADER_SIZE  # 0x14

OGG_MAGIC = b"OggS"
OGG_PAGE_HEADER_SIZE = 27
OGG_META_PEEK_SIZE = OGG_PAGE_HEADER_SIZE + 255 + 30
VORBIS_ID_HEADER = b"\x01vorbis"
_VORBIS_MIN_PACKET_SIZE = 16


def _locate_ogg_offset(reader: BinaryReader) -> int:
    """Validate the OGV header, `fmt ` chunk, and `data` chunk; return payload offset."""
    reader.seek(0)
    if reader.length >= 0 and reader.length < _MIN_HEADER_SIZE:
        raise CorruptArchiveError(
            f"OGV stream too short in '{reader.name}': "
            f"expected at least {_MIN_HEADER_SIZE} bytes, got {reader.length}"
        )
    magic = reader.read(len(OGV_MAGIC))
    if magic != OGV_MAGIC:
        raise CorruptArchiveError(
            f"Invalid OGV signature in '{reader.name}': "
            f"expected {OGV_MAGIC!r}, got {magic!r}"
        )

    reader.seek(_FMT_OFFSET)
    fmt_header = reader.read(_CHUNK_HEADER_SIZE)
    if len(fmt_header) != _CHUNK_HEADER_SIZE:
        raise CorruptArchiveError(
            f"Truncated OGV 'fmt ' chunk header in '{reader.name}'"
        )
    if fmt_header[:4] != _FMT_TAG:
        raise CorruptArchiveError(
            f"Invalid OGV 'fmt ' chunk tag in '{reader.name}': got {fmt_header[:4]!r}"
        )

    fmt_size = struct.unpack_from("<I", fmt_header, 4)[0]
    data_offset = _MIN_HEADER_SIZE + fmt_size
    if reader.length >= 0 and data_offset + _CHUNK_HEADER_SIZE > reader.length:
        raise CorruptArchiveError(
            f"OGV 'fmt ' chunk size {fmt_size} exceeds stream length in '{reader.name}'"
        )

    reader.seek(data_offset)
    data_header = reader.read(_CHUNK_HEADER_SIZE)
    if len(data_header) != _CHUNK_HEADER_SIZE:
        raise CorruptArchiveError(
            f"Truncated OGV 'data' chunk header in '{reader.name}'"
        )
    if data_header[:4] != _DATA_TAG:
        raise CorruptArchiveError(
            f"Invalid OGV 'data' chunk tag in '{reader.name}': got {data_header[:4]!r}"
        )
    return data_offset + _CHUNK_HEADER_SIZE


def _validate_ogg_magic(data: bytes, name: str) -> None:
    if len(data) < len(OGG_MAGIC) or data[:4] != OGG_MAGIC:
        raise CorruptArchiveError(
            f"Invalid Ogg payload in OGV stream '{name}': "
            f"missing {OGG_MAGIC!r} capture pattern"
        )


def _parse_ogg_vorbis_meta(data: bytes) -> tuple[int, int]:
    """Extract (sample_rate, channels) from the first Ogg Vorbis ID header, if present."""
    if len(data) < OGG_PAGE_HEADER_SIZE:
        return (0, 0)
    page_segments = data[26]
    body_offset = OGG_PAGE_HEADER_SIZE + page_segments
    if len(data) < body_offset + _VORBIS_MIN_PACKET_SIZE:
        return (0, 0)
    if data[body_offset : body_offset + len(VORBIS_ID_HEADER)] != VORBIS_ID_HEADER:
        return (0, 0)
    channels = data[body_offset + 11]
    sample_rate = struct.unpack_from("<I", data, body_offset + 12)[0]
    return (sample_rate, channels)


@register_audio_decoder
class ShiinaRioOgvDecoder(NativeAudioDecoder):
    """Unwraps ShiinaRio OGV audio files to standard Ogg/Vorbis streams."""

    tag: ClassVar[str] = "OGV"
    kind: ClassVar[str] = "audio"
    description: ClassVar[str] = "ShiinaRio audio format (Ogg/Vorbis)"
    extensions: ClassVar[tuple[str, ...]] = ("ogv",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        pos = reader.tell()
        try:
            reader.seek(0)
            header = reader.peek(_MIN_HEADER_SIZE)
            if len(header) < _MIN_HEADER_SIZE:
                return False
            if header[:4] != OGV_MAGIC:
                return False
            if header[_FMT_OFFSET : _FMT_OFFSET + 4] != _FMT_TAG:
                return False
            fmt_size = struct.unpack_from("<I", header, _FMT_OFFSET + 4)[0]
            data_offset = _MIN_HEADER_SIZE + fmt_size
            if reader.length >= 0 and data_offset + _CHUNK_HEADER_SIZE > reader.length:
                return False
            reader.seek(data_offset)
            data_header = reader.peek(4)
            return data_header == _DATA_TAG
        finally:
            reader.seek(pos)

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        ogg_offset = _locate_ogg_offset(reader)
        reader.seek(ogg_offset)
        remaining = reader.remaining()
        if remaining >= 0:
            if remaining > MAX_AUDIO_BYTES:
                raise CorruptArchiveError(
                    f"OGV payload exceeds {MAX_AUDIO_BYTES} byte limit in '{reader.name}'"
                )
            if remaining < len(OGG_MAGIC):
                raise CorruptArchiveError(
                    f"Truncated OGV payload in '{reader.name}': "
                    f"only {remaining} bytes after header"
                )
            head = reader.read(min(remaining, OGG_META_PEEK_SIZE))
        else:
            head = reader.read(len(OGG_MAGIC))
        _validate_ogg_magic(head, reader.name)
        sample_rate, channels = _parse_ogg_vorbis_meta(head)
        return AudioMeta(
            format=self.tag,
            container="ogg",
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
            duration_seconds=None,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        ogg_offset = _locate_ogg_offset(reader)
        reader.seek(ogg_offset)
        remaining = reader.remaining()
        if remaining < 0:
            raise CorruptArchiveError(
                f"Cannot determine OGV payload size for non-seekable stream '{reader.name}'"
            )
        if remaining > MAX_AUDIO_BYTES:
            raise CorruptArchiveError(
                f"OGV payload exceeds {MAX_AUDIO_BYTES} byte limit in '{reader.name}'"
            )
        if remaining < len(OGG_MAGIC):
            raise CorruptArchiveError(
                f"Truncated OGV payload in '{reader.name}': "
                f"only {remaining} bytes after header"
            )
        payload = reader.read(remaining)
        _validate_ogg_magic(payload, reader.name)
        sample_rate, channels = _parse_ogg_vorbis_meta(payload)
        return DecodedAudio(
            format=self.tag,
            container="ogg",
            data=payload,
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )
