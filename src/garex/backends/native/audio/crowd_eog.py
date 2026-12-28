"""Pure-Python native decoder for Crowd EOG (`.eog`, `.amb`) audio streams.

An EOG file prepends an 8-byte header beginning with `b"CRM\\x00"` (uint32 LE
`0x004D5243`) in front of a standard Ogg/Vorbis bitstream.

Reference: https://github.com/morkt/GARbro/blob/master/ArcFormats/Crowd/AudioEOG.cs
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

EOG_MAGIC = b"CRM\x00"  # 0x004D5243 little-endian
EOG_HEADER_SIZE = 8
OGG_MAGIC = b"OggS"
OGG_PAGE_HEADER_SIZE = 27
OGG_META_PEEK_SIZE = OGG_PAGE_HEADER_SIZE + 255 + 30
VORBIS_ID_HEADER = b"\x01vorbis"
_VORBIS_MIN_PACKET_SIZE = 16


def _validate_eog_header(reader: BinaryReader) -> None:
    """Seek to start and validate the 8-byte Crowd EOG wrapper header."""
    reader.seek(0)
    header = reader.read(EOG_HEADER_SIZE)
    if header[:4] != EOG_MAGIC:
        raise CorruptArchiveError(
            f"Invalid EOG signature in '{reader.name}': expected {EOG_MAGIC!r}, got {header[:4]!r}"
        )


def _validate_ogg_magic(data: bytes, name: str) -> None:
    if len(data) < len(OGG_MAGIC) or data[:4] != OGG_MAGIC:
        raise CorruptArchiveError(
            f"Invalid Ogg payload in EOG stream '{name}': missing {OGG_MAGIC!r} capture pattern"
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


def _read_bounded_payload(reader: BinaryReader) -> bytes:
    """Read remaining stream bytes while enforcing MAX_AUDIO_BYTES."""
    remaining = reader.remaining()
    if remaining < 0:
        raise CorruptArchiveError(
            f"Cannot determine EOG payload size for non-seekable stream '{reader.name}'"
        )
    if remaining > MAX_AUDIO_BYTES:
        raise CorruptArchiveError(
            f"EOG payload exceeds {MAX_AUDIO_BYTES} byte limit in '{reader.name}'"
        )
    if remaining < len(OGG_MAGIC):
        raise CorruptArchiveError(
            f"Truncated EOG payload in '{reader.name}': only {remaining} bytes after header"
        )
    return reader.read(remaining)


@register_audio_decoder
class CrowdEogDecoder(NativeAudioDecoder):
    """Unwraps Crowd engine EOG audio files to standard Ogg/Vorbis streams."""

    tag: ClassVar[str] = "EOG"
    kind: ClassVar[str] = "audio"
    description: ClassVar[str] = "Crowd engine audio format (Ogg/Vorbis)"
    extensions: ClassVar[tuple[str, ...]] = ("eog", "amb")
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        reader.seek(0)
        return reader.peek(4) == EOG_MAGIC

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        _validate_eog_header(reader)
        remaining = reader.remaining()
        if remaining >= 0:
            if remaining > MAX_AUDIO_BYTES:
                raise CorruptArchiveError(
                    f"EOG payload exceeds {MAX_AUDIO_BYTES} byte limit in '{reader.name}'"
                )
            if remaining < len(OGG_MAGIC):
                raise CorruptArchiveError(
                    f"Truncated EOG payload in '{reader.name}': only {remaining} bytes after header"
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
        _validate_eog_header(reader)
        payload = _read_bounded_payload(reader)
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
