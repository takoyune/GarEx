"""Pure-Python decoder for Mixwill soft PB00 planar RLE images."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_PB00_SIGNATURE = b"PB00"
_PB00_HEADER_SIZE = 0x20
_SUPPORTED_CHANNELS = (3, 4)


@dataclass(frozen=True)
class _Pb00Header:
    width: int
    height: int
    channels: int
    channel_table: tuple[int, int, int, int]


def _parse_header(reader: BinaryReader, fmt: str) -> _Pb00Header:
    """Read and validate the 32-byte PB00 header."""
    reader.seek(0)
    header = reader.read(_PB00_HEADER_SIZE)
    if header[:4] != _PB00_SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid signature {header[:4]!r}, expected {_PB00_SIGNATURE!r}"
        )
    channels, width, height = struct.unpack_from("<iII", header, 4)
    if channels not in _SUPPORTED_CHANNELS:
        raise CorruptArchiveError(
            f"{fmt}: unsupported channel count {channels}, expected 3 or 4"
        )
    validate_image_dimensions(width, height, fmt=fmt)
    channel_table = struct.unpack_from("<4i", header, 0x10)
    for idx in range(channels):
        if channel_table[idx] < 0:
            raise CorruptArchiveError(
                f"{fmt}: negative channel {idx} length {channel_table[idx]}"
            )
    return _Pb00Header(
        width=width,
        height=height,
        channels=channels,
        channel_table=channel_table,
    )


def _decode_channel(
    stream: bytes,
    pixels: bytearray,
    channel_offset: int,
    channels: int,
    pixel_count: int,
    fmt: str,
) -> None:
    """Decode one PackBits-like RLE channel plane into interleaved RGB(A) pixels."""
    src = 0
    src_len = len(stream)
    dst = channel_offset
    written = 0

    while src < src_len:
        ctl = stream[src]
        src += 1
        b = ctl - 256 if ctl >= 128 else ctl
        if b >= 0:
            count = b + 1
            if src + count > src_len:
                raise CorruptArchiveError(
                    f"{fmt}: truncated literal run in channel {channel_offset} "
                    f"(need {count} bytes at offset {src}, have {src_len - src})"
                )
            if written + count > pixel_count:
                raise CorruptArchiveError(
                    f"{fmt}: literal run overflows channel {channel_offset} "
                    f"({written + count} > {pixel_count})"
                )
            end_dst = dst + count * channels
            pixels[dst:end_dst:channels] = stream[src : src + count]
            src += count
            dst = end_dst
            written += count
        else:
            count = 1 - b
            if src >= src_len:
                raise CorruptArchiveError(
                    f"{fmt}: truncated repeat run in channel {channel_offset} "
                    f"at offset {src}"
                )
            if written + count > pixel_count:
                raise CorruptArchiveError(
                    f"{fmt}: repeat run overflows channel {channel_offset} "
                    f"({written + count} > {pixel_count})"
                )
            value = stream[src]
            src += 1
            end_dst = dst + count * channels
            pixels[dst:end_dst:channels] = bytes((value,)) * count
            dst = end_dst
            written += count


@register_image_decoder
class MixwillPb00Decoder(NativeImageDecoder):
    """Decoder for Mixwill soft PB00 24-bit RGB / 32-bit RGBA images."""

    tag: ClassVar[str] = "PB00"
    description: ClassVar[str] = "Mixwill soft image format"
    extensions: ClassVar[tuple[str, ...]] = ("pb",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the PB00 signature and full header."""
        if reader.length >= 0 and reader.length < _PB00_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_PB00_HEADER_SIZE)
        return len(header) >= _PB00_HEADER_SIZE and header[:4] == _PB00_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read PB00 image dimensions and metadata without decoding pixels."""
        info = _parse_header(reader, self.tag)
        return ImageMeta(
            width=info.width,
            height=info.height,
            bpp=info.channels * 8,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode a PB00 image into a top-down RGB or RGBA DecodedImage."""
        info = _parse_header(reader, self.tag)
        total_plane_bytes = sum(info.channel_table[: info.channels])
        if reader.length >= 0 and _PB00_HEADER_SIZE + total_plane_bytes > reader.length:
            raise CorruptArchiveError(
                f"{self.tag}: channel table exceeds stream length "
                f"({_PB00_HEADER_SIZE + total_plane_bytes} > {reader.length})"
            )

        pixel_count = info.width * info.height
        pixels = bytearray(pixel_count * info.channels)
        reader.seek(_PB00_HEADER_SIZE)

        for ch in range(info.channels):
            plane_len = info.channel_table[ch]
            plane = reader.read(plane_len)
            _decode_channel(plane, pixels, ch, info.channels, pixel_count, self.tag)

        mode = "RGBA" if info.channels == 4 else "RGB"
        return DecodedImage(
            width=info.width,
            height=info.height,
            mode=mode,
            pixels=bytes(pixels),
        )
