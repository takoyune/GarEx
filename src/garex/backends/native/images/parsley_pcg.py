"""Native decoder for Software House Parsley PCG images.

Reference:
    https://github.com/morkt/GARbro/blob/master/ArcFormats/Software%20House%20Parsley/ImagePCG.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    MAX_IMAGE_PIXELS,
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_PCG_SIGNATURE = b"PCG0"
_HEADER_SIZE = 0x14


@register_image_decoder
class ParsleyPcgDecoder(NativeImageDecoder):
    """Decoder for Software House Parsley PCG (PCG0) BGRA32 images."""

    tag: ClassVar[str] = "PCG"
    description: ClassVar[str] = "Software House Parsley image format"
    extensions: ClassVar[tuple[str, ...]] = ("pcg",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid PCG0 header and matching length."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HEADER_SIZE)
        if len(header) != _HEADER_SIZE:
            return False
        if header[:4] != _PCG_SIGNATURE:
            return False
        width, height = struct.unpack_from("<II", header, 12)
        if width == 0 or height == 0:
            return False
        if width > MAX_IMAGE_DIM or height > MAX_IMAGE_DIM:
            return False
        if width * height > MAX_IMAGE_PIXELS:
            return False
        if reader.length >= 0 and reader.length != width * height * 4 + _HEADER_SIZE:
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read and validate PCG header metadata."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"PCG: stream too short ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        reader.seek(0)
        header = reader.read_exact(_HEADER_SIZE)
        if header[:4] != _PCG_SIGNATURE:
            raise CorruptArchiveError(
                f"PCG: invalid signature {header[:4]!r} (expected {_PCG_SIGNATURE!r})"
            )
        width, height = struct.unpack_from("<II", header, 12)
        validate_image_dimensions(width, height, fmt="PCG")
        expected_size = width * height * 4 + _HEADER_SIZE
        if reader.length >= 0 and reader.length != expected_size:
            raise CorruptArchiveError(
                f"PCG: file length {reader.length} != expected {expected_size} "
                f"for {width}x{height} BGRA32"
            )
        return ImageMeta(width=width, height=height, bpp=32, format="PCG")

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode PCG0 BGRA32 pixels into a top-down RGBA DecodedImage."""
        meta = self.read_meta(reader)
        reader.seek(_HEADER_SIZE)
        pixel_bytes = reader.read_exact(meta.width * meta.height * 4)
        rgba = bgra_to_rgba(pixel_bytes)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGBA",
            pixels=rgba,
        )
