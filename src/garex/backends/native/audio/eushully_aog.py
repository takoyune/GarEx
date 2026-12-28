"""Pure-Python native decoder for Eushully System3 AOG/SYS3 audio files.

Ported from GARbro's `ArcFormats/Eushully/AudioAOG.cs`:
https://github.com/morkt/GARbro/blob/master/ArcFormats/Eushully/AudioAOG.cs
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

AOG_MAGIC = b"AOGG"  # 0x47474F41 little-endian uint32
OGG_MAGIC = b"OggS"
OGG_OFFSET = 0x14
HEADER_SIZE = 0x18

# Ogg page header is 27 bytes + up to 255 lacing bytes; Vorbis ID packet is 30 bytes.
_VORBIS_PEEK_BYTES = 27 + 255 + 30
_VORBIS_ID_PREFIX = b"\x01vorbis"


def _parse_vorbis_id_meta(ogg_head: bytes) -> tuple[int, int]:
    """Extract (channels, sample_rate) from an initial Ogg Vorbis ID page.

    Returns (0, 0) when the stream does not begin with a valid Vorbis
    identification header.
    """
    if len(ogg_head) < 27 or ogg_head[:4] != OGG_MAGIC:
        return (0, 0)
    page_segments = ogg_head[26]
    packet_offset = 27 + page_segments
    if len(ogg_head) < packet_offset + 16:
        return (0, 0)
    packet = ogg_head[packet_offset:]
    if not packet.startswith(_VORBIS_ID_PREFIX):
        return (0, 0)
    version, channels, sample_rate = struct.unpack_from("<IBI", packet, 7)
    if version != 0:
        return (0, 0)
    return (channels, sample_rate)


def _validate_header(reader: BinaryReader) -> None:
    """Seek to start and validate the 0x18-byte AOG/SYS3 header."""
    reader.seek(0)
    header = reader.read(HEADER_SIZE)
    if header[:4] != AOG_MAGIC:
        raise CorruptArchiveError(
            f"Invalid AOG/SYS3 signature in '{reader.name}': {header[:4]!r}"
        )
    if header[OGG_OFFSET:HEADER_SIZE] != OGG_MAGIC:
        raise CorruptArchiveError(
            f"Missing OggS stream marker at 0x{OGG_OFFSET:X} in '{reader.name}': "
            f"{header[OGG_OFFSET:HEADER_SIZE]!r}"
        )


@register_audio_decoder
class EushullyAogDecoder(NativeAudioDecoder):
    """Unwraps Eushully System3 AOG/SYS3 (`AOGG`) containers to raw Ogg streams."""

    tag: ClassVar[str] = "AOG/SYS3"
    description: ClassVar[str] = "System3 engine audio format"
    extensions: ClassVar[tuple[str, ...]] = (".aog",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        reader.seek(0)
        if 0 <= reader.length < HEADER_SIZE:
            return False
        header = reader.peek(HEADER_SIZE)
        if len(header) < HEADER_SIZE:
            return False
        return header[:4] == AOG_MAGIC and header[OGG_OFFSET:HEADER_SIZE] == OGG_MAGIC

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        _validate_header(reader)
        reader.seek(OGG_OFFSET)
        ogg_head = reader.peek(_VORBIS_PEEK_BYTES)
        channels, sample_rate = _parse_vorbis_id_meta(ogg_head)
        return AudioMeta(
            format=self.tag,
            container="ogg",
            sample_rate=sample_rate,
            channels=channels,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        _validate_header(reader)
        reader.seek(OGG_OFFSET)
        remaining = reader.remaining()
        if remaining > MAX_AUDIO_BYTES:
            raise CorruptArchiveError(
                f"AOG/SYS3 payload ({remaining} bytes) exceeds {MAX_AUDIO_BYTES} byte limit "
                f"in '{reader.name}'"
            )
        if remaining < 0:
            ogg_data = reader.read(MAX_AUDIO_BYTES + 1)
            if len(ogg_data) > MAX_AUDIO_BYTES:
                raise CorruptArchiveError(
                    f"AOG/SYS3 payload exceeds {MAX_AUDIO_BYTES} byte limit in '{reader.name}'"
                )
        else:
            ogg_data = reader.read(remaining)
        channels, sample_rate = _parse_vorbis_id_meta(ogg_data[:_VORBIS_PEEK_BYTES])
        return DecodedAudio(
            format=self.tag,
            container="ogg",
            data=ogg_data,
            sample_rate=sample_rate,
            channels=channels,
        )
