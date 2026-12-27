"""Pure-Python decoder for Studio e.go! ANT 32-bit BGRA bitmap images."""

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

_ANT_SIGNATURE = b"ANTI"
_ANT_HEADER_SIZE = 0x18


@register_image_decoder
class StudioEgoAntDecoder(NativeImageDecoder):
    """Decoder for Studio e.go! ANT alpha-RLE 32-bit BGRA bitmap images."""

    tag: ClassVar[str] = "ANT"
    description: ClassVar[str] = "Studio e.go! bitmap format"
    extensions: ClassVar[tuple[str, ...]] = ("ant",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid ANTI header signature."""
        if reader.length >= 0 and reader.length < _ANT_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_ANT_HEADER_SIZE)
        return len(header) >= _ANT_HEADER_SIZE and header[:4] == _ANT_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse ANT header metadata and validate image dimensions."""
        reader.seek(0)
        header = reader.read(_ANT_HEADER_SIZE)
        if header[:4] != _ANT_SIGNATURE:
            raise CorruptArchiveError(
                f"ANT: invalid signature {header[:4]!r}, expected {_ANT_SIGNATURE!r}"
            )
        width, height = struct.unpack_from("<II", header, 0x0C)
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=32,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode ANT alpha-RLE pixel stream into a top-down RGBA DecodedImage."""
        meta = self.read_meta(reader)
        total_bytes = meta.width * meta.height * 4
        pixels = bytearray(total_bytes)

        reader.seek(_ANT_HEADER_SIZE)
        dst = 0
        for _ in range(meta.height):
            while dst < total_bytes:
                a = reader.read_u8()
                if a == 0:
                    count = reader.read_u8()
                    if count == 0:
                        break
                    dst += count * 4
                    if dst > total_bytes:
                        raise CorruptArchiveError(
                            f"ANT: transparent skip run overflows buffer "
                            f"({dst} > {total_bytes})"
                        )
                else:
                    pixels[dst : dst + 3] = reader.read(3)
                    pixels[dst + 3] = a
                    dst += 4

        rgba = bgra_to_rgba(bytes(pixels))
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGBA",
            pixels=rgba,
        )
