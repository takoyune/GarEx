"""Pure-Python native decoder for Key OGGPAK audio resources.

Reference:
    https://github.com/morkt/GARbro/blob/master/ArcFormats/Key/AudioOGGPAK.cs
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

OGGPAK_MAGIC = b"OGGPAK"
OGGPAK_HEADER_SIZE = 0x0F
OGGPAK_LENGTH_OFFSET = 0x0B
OGG_PAGE_MAGIC = b"OggS"
VORBIS_ID_HEADER = b"\x01vorbis"


def _parse_header(reader: BinaryReader) -> int:
    """Validate the 15-byte OGGPAK header and return the embedded payload length."""
    reader.seek(0)
    header = reader.read(OGGPAK_HEADER_SIZE)
    if header[: len(OGGPAK_MAGIC)] != OGGPAK_MAGIC:
        raise CorruptArchiveError(
            f"Invalid OGGPAK signature in '{reader.name}': expected {OGGPAK_MAGIC!r}, "
            f"got {header[: len(OGGPAK_MAGIC)]!r}"
        )
    (payload_length,) = struct.unpack_from("<I", header, OGGPAK_LENGTH_OFFSET)
    if payload_length == 0:
        raise CorruptArchiveError(f"OGGPAK payload length is zero in '{reader.name}'")
    if payload_length > MAX_AUDIO_BYTES:
        raise CorruptArchiveError(
            f"OGGPAK payload length {payload_length} exceeds {MAX_AUDIO_BYTES} byte limit "
            f"in '{reader.name}'"
        )
    if reader.length >= 0 and OGGPAK_HEADER_SIZE + payload_length > reader.length:
        raise CorruptArchiveError(
            f"OGGPAK payload out of bounds in '{reader.name}': "
            f"header={OGGPAK_HEADER_SIZE}, length={payload_length}, file_size={reader.length}"
        )
    return payload_length


def _parse_ogg_vorbis_info(data: bytes) -> tuple[int, int]:
    """Extract (sample_rate, channels) from an Ogg Vorbis ID page, or (0, 0)."""
    if len(data) < 27 or not data.startswith(OGG_PAGE_MAGIC):
        return 0, 0
    num_segments = data[26]
    body_offset = 27 + num_segments
    if len(data) < body_offset + 16:
        return 0, 0
    if data[body_offset : body_offset + len(VORBIS_ID_HEADER)] != VORBIS_ID_HEADER:
        return 0, 0
    version = struct.unpack_from("<I", data, body_offset + 7)[0]
    if version != 0:
        return 0, 0
    channels = data[body_offset + 11]
    sample_rate = struct.unpack_from("<I", data, body_offset + 12)[0]
    return sample_rate, channels


@register_audio_decoder
class KeyOggPakDecoder(NativeAudioDecoder):
    """Decoder for Key OGGPAK audio wrapper resources."""

    tag: ClassVar[str] = "OGGPAK"
    kind: ClassVar[str] = "audio"
    description: ClassVar[str] = "Key audio resource"
    extensions: ClassVar[tuple[str, ...]] = ()
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the 6-byte OGGPAK signature."""
        if reader.length >= 0 and reader.length < OGGPAK_HEADER_SIZE:
            return False
        reader.seek(0)
        head = reader.peek(OGGPAK_HEADER_SIZE)
        if len(head) < OGGPAK_HEADER_SIZE:
            return False
        return head[: len(OGGPAK_MAGIC)] == OGGPAK_MAGIC

    def read_meta(self, reader: BinaryReader) -> AudioMeta:
        """Read OGGPAK metadata without copying the full embedded Ogg stream."""
        payload_length = _parse_header(reader)
        head = reader.peek(min(payload_length, 256))
        sample_rate, channels = _parse_ogg_vorbis_info(head)
        return AudioMeta(
            format=self.tag,
            container="ogg",
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )

    def decode(self, reader: BinaryReader) -> DecodedAudio:
        """Unwrap the embedded Ogg audio stream from the OGGPAK container."""
        payload_length = _parse_header(reader)
        payload = reader.read(payload_length)
        sample_rate, channels = _parse_ogg_vorbis_info(payload)
        return DecodedAudio(
            format=self.tag,
            container="ogg",
            data=payload,
            sample_rate=sample_rate,
            channels=channels,
            bits_per_sample=0,
        )
