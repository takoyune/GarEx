"""Pure-Python decoder for Interheart KG (GCGK) 32-bit BGRA images."""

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

_KG_SIGNATURE = b"GCGK"
_KG_HEADER_SIZE = 12


@register_image_decoder
class InterheartKgDecoder(NativeImageDecoder):
    """Decoder for Interheart KG row-indexed alpha-RLE 32-bit images."""

    tag: ClassVar[str] = "KG"
    description: ClassVar[str] = "Interheart image format"
    extensions: ClassVar[tuple[str, ...]] = ("kg",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid GCGK header."""
        if reader.length >= 0 and reader.length < _KG_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_KG_HEADER_SIZE)
        if len(header) < _KG_HEADER_SIZE or header[:4] != _KG_SIGNATURE:
            return False
        (packed_size,) = struct.unpack_from("<i", header, 8)
        return packed_size > 0

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse KG header metadata and validate image dimensions."""
        reader.seek(0)
        header = reader.read(_KG_HEADER_SIZE)
        sig, width, height, packed_size = struct.unpack("<4sHHi", header)
        if sig != _KG_SIGNATURE:
            raise CorruptArchiveError(
                f"KG: invalid signature {sig!r}, expected {_KG_SIGNATURE!r}"
            )
        if packed_size <= 0:
            raise CorruptArchiveError(f"KG: invalid packed_size {packed_size}")
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=32,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode KG row-offset alpha-RLE stream into a top-down RGBA DecodedImage."""
        meta = self.read_meta(reader)
        width = meta.width
        height = meta.height

        reader.seek(_KG_HEADER_SIZE)
        table_bytes = reader.read(height * 4)
        offset_table = struct.unpack(f"<{height}I", table_bytes)
        base_offset = reader.tell()

        total_bytes = width * height * 4
        pixels = bytearray(total_bytes)
        dst = 0

        for row_index, offset in enumerate(offset_table):
            reader.seek(base_offset + offset)
            x = 0
            while x < width:
                alpha = reader.read_u8()
                count = reader.read_u8()
                if count == 0:
                    count = 0x100
                if x + count > width:
                    raise CorruptArchiveError(
                        f"KG: row {row_index} packet run overflows width "
                        f"({x + count} > {width})"
                    )
                if alpha == 0:
                    dst += count * 4
                else:
                    rgb = reader.read(count * 3)
                    for n in range(count):
                        src = n * 3
                        pixels[dst] = rgb[src]
                        pixels[dst + 1] = rgb[src + 1]
                        pixels[dst + 2] = rgb[src + 2]
                        pixels[dst + 3] = alpha
                        dst += 4
                x += count

        return DecodedImage(
            width=width,
            height=height,
            mode="RGBA",
            pixels=bytes(pixels),
        )
