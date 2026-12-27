"""Pure-Python decoder for Cmvs/Cvns MSK0 8-bit grayscale images."""

from __future__ import annotations

import struct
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

_MSK0_SIGNATURE = b"MSK0"
_MSK0_HEADER_SIZE = 0x10


@register_image_decoder
class CmvsMsk0Decoder(NativeImageDecoder):
    """Decoder for Cvns engine MSK0 uncompressed 8-bit grayscale images."""

    tag: ClassVar[str] = "MSK0"
    description: ClassVar[str] = "Cvns engine grayscale image format"
    extensions: ClassVar[tuple[str, ...]] = ("msk",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid MSK0 header signature."""
        if reader.length >= 0 and reader.length < _MSK0_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_MSK0_HEADER_SIZE)
        return len(header) >= _MSK0_HEADER_SIZE and header[:4] == _MSK0_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse MSK0 header metadata and validate image dimensions."""
        reader.seek(0)
        header = reader.read(_MSK0_HEADER_SIZE)
        if header[:4] != _MSK0_SIGNATURE:
            raise CorruptArchiveError(
                f"MSK0: invalid signature {header[:4]!r}, expected {_MSK0_SIGNATURE!r}"
            )
        width, height = struct.unpack_from("<II", header, 8)
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=8,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode MSK0 pixel payload into a top-down grayscale DecodedImage."""
        meta = self.read_meta(reader)
        pixel_count = meta.width * meta.height
        if reader.length >= 0 and reader.length - _MSK0_HEADER_SIZE < pixel_count:
            raise CorruptArchiveError(
                f"MSK0: truncated pixel data: need {pixel_count} bytes, "
                f"have {max(0, reader.length - _MSK0_HEADER_SIZE)}"
            )
        reader.seek(_MSK0_HEADER_SIZE)
        pixels = reader.read(pixel_count)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="L",
            pixels=pixels,
        )
