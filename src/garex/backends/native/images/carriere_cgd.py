"""Pure-Python native decoder for Carriere CGD images (`CGD/CARRIERE`).

Reference:
- https://github.com/morkt/GARbro/blob/master/ArcFormats/Carriere/ImageCGD.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_SIGNATURE = b"cgd\x00"  # 0x00646763 little-endian
_HEADER_SIZE = 0x14


@register_image_decoder
class CarriereCgdDecoder(NativeImageDecoder):
    """Decoder for uncompressed BGRA32 Carriere CGD images."""

    tag: ClassVar[str] = "CGD/CARRIERE"
    description: ClassVar[str] = "Carriere image format"
    extensions: ClassVar[tuple[str, ...]] = ("cgd",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream starts with a valid CGD/CARRIERE header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HEADER_SIZE)
        if len(header) < _HEADER_SIZE or header[:4] != _SIGNATURE:
            return False
        width, height = struct.unpack_from("<II", header, 12)
        return width > 0 and height > 0

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read CGD/CARRIERE header metadata and validate dimensions."""
        reader.seek(0)
        header = reader.read(_HEADER_SIZE)
        if header[:4] != _SIGNATURE:
            raise CorruptArchiveError("CGD/CARRIERE: invalid signature")
        width, height = struct.unpack_from("<II", header, 12)
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=32,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode an uncompressed top-down BGRA32 CGD image to RGBA."""
        meta = self.read_meta(reader)
        expected_bytes = meta.width * meta.height * 4
        reader.seek(_HEADER_SIZE)
        remaining = reader.remaining()
        if remaining >= 0 and remaining < expected_bytes:
            raise CorruptArchiveError(
                f"CGD/CARRIERE: truncated pixel data ({remaining} < {expected_bytes})"
            )
        raw_bgra = reader.read(expected_bytes)
        rgba = bgra_to_rgba(raw_bgra, force_opaque=False)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGBA",
            pixels=rgba,
            offset_x=meta.offset_x,
            offset_y=meta.offset_y,
        )
