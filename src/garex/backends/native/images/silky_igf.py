"""Native pure-Python decoder for Silky's IGF image format.

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ImageIGF.cs
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr_to_rgb,
    bgra_to_rgba,
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_SIGNATURE = b"ZEUS"
_HEADER_SIZE = 0x14
_FLAG_PACKED = 0x80000000
_LZSS_FRAME_FILL = 0x20
_SUPPORTED_BPP = (8, 24, 32)


@dataclass(frozen=True)
class _IgfHeader:
    width: int
    height: int
    bpp: int
    unpacked_size: int
    is_packed: bool


def _parse_header(reader: BinaryReader) -> _IgfHeader:
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(f"IGF: header truncated ({reader.length} bytes)")
    reader.seek(0)
    header = reader.read(_HEADER_SIZE)
    if len(header) < _HEADER_SIZE:
        raise CorruptArchiveError(f"IGF: header truncated ({len(header)} bytes)")
    if header[:4] != _SIGNATURE:
        raise CorruptArchiveError("IGF: invalid signature (expected 'ZEUS')")

    width, height, unpacked_size, flags = struct.unpack_from("<IIiI", header, 4)
    validate_image_dimensions(width, height, fmt="IGF")

    bpp = flags & 0xFF
    if bpp == 0:
        bpp = 32
    if bpp not in _SUPPORTED_BPP:
        raise CorruptArchiveError(f"IGF: unsupported bit depth {bpp}")

    is_packed = bool(flags & _FLAG_PACKED)
    return _IgfHeader(
        width=width,
        height=height,
        bpp=bpp,
        unpacked_size=unpacked_size,
        is_packed=is_packed,
    )


@register_image_decoder
class SilkyIgfDecoder(NativeImageDecoder):
    """Decoder for Silky's IGF image format."""

    tag: ClassVar[str] = "IGF"
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = "Silky's image format"
    extensions: ClassVar[tuple[str, ...]] = (".igf",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        return reader.read(4) == _SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        hdr = _parse_header(reader)
        return ImageMeta(width=hdr.width, height=hdr.height, bpp=hdr.bpp, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        hdr = _parse_header(reader)
        channels = hdr.bpp // 8
        expected_size = hdr.width * hdr.height * channels

        reader.seek(_HEADER_SIZE)
        if hdr.is_packed:
            if hdr.unpacked_size < expected_size:
                raise CorruptArchiveError(
                    f"IGF: unpacked_size {hdr.unpacked_size} smaller than expected {expected_size}"
                )
            remaining = reader.remaining()
            if remaining == 0:
                raise CorruptArchiveError("IGF: empty compressed payload")
            payload = reader.read(remaining) if remaining > 0 else reader._stream.read()
            pixels = decompress_lzss(
                payload,
                uncompressed_size=hdr.unpacked_size,
                frame_fill=_LZSS_FRAME_FILL,
            )
            if len(pixels) < expected_size:
                raise CorruptArchiveError(
                    f"IGF: decompressed buffer too short ({len(pixels)} < {expected_size})"
                )
        else:
            remaining = reader.remaining()
            if remaining >= 0 and remaining < expected_size:
                raise CorruptArchiveError(
                    f"IGF: unexpected end of file (need {expected_size} bytes, got {remaining})"
                )
            pixels = reader.read(expected_size)
            if len(pixels) < expected_size:
                raise CorruptArchiveError(
                    f"IGF: unexpected end of file (need {expected_size} bytes, got {len(pixels)})"
                )

        flipped = flip_rows(pixels[:expected_size], hdr.width, hdr.height, channels)
        if hdr.bpp == 32:
            return DecodedImage(
                width=hdr.width,
                height=hdr.height,
                mode="RGBA",
                pixels=bgra_to_rgba(flipped),
            )
        if hdr.bpp == 24:
            return DecodedImage(
                width=hdr.width,
                height=hdr.height,
                mode="RGB",
                pixels=bgr_to_rgb(flipped),
            )
        return DecodedImage(
            width=hdr.width,
            height=hdr.height,
            mode="L",
            pixels=flipped,
        )
