"""Pure-Python decoder for Seraphim engine CP3 multi-frame images."""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgra_to_rgba,
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_SIGNATURE = b"CP3X"
_HEADER_SIZE = 0x3C
_OFFSET_WIDTH = 0x34
_OFFSET_HEIGHT = 0x38


@register_image_decoder
class SeraphimCp3ImageDecoder(NativeImageDecoder):
    """Decoder for uncompressed bottom-up 32-bit BGRA CP3 images (Seraphim engine)."""

    tag: ClassVar[str] = "CP3"
    description: ClassVar[str] = "Seraphim engine multi-frame image"
    extensions: ClassVar[tuple[str, ...]] = ("cp3",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid CP3 header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            header = reader.read(_HEADER_SIZE)
        except CorruptArchiveError:
            return False
        if header[:4] != _SIGNATURE:
            return False
        width, height = struct.unpack_from("<II", header, _OFFSET_WIDTH)
        try:
            validate_image_dimensions(width, height, fmt=self.tag)
        except CorruptArchiveError:
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 60-byte (0x3C) CP3 image header."""
        reader.seek(0)
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"CP3: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        header = reader.read(_HEADER_SIZE)
        if header[:4] != _SIGNATURE:
            raise CorruptArchiveError(f"CP3: invalid signature {header[:4]!r}")
        width, height = struct.unpack_from("<II", header, _OFFSET_WIDTH)
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(width=width, height=height, bpp=32, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode bottom-up BGRA32 pixels into a top-down RGBA DecodedImage."""
        meta = self.read_meta(reader)
        stride = meta.width * 4
        expected_size = stride * meta.height
        reader.seek(_HEADER_SIZE)
        remaining = reader.remaining()
        if remaining >= 0 and remaining < expected_size:
            raise CorruptArchiveError(
                f"CP3: truncated pixel data ({remaining} < {expected_size} bytes)"
            )
        raw_bgra = reader.read(expected_size)
        top_down_bgra = flip_rows(raw_bgra, meta.width, meta.height, 4)
        rgba = bgra_to_rgba(top_down_bgra)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGBA",
            pixels=rgba,
        )
