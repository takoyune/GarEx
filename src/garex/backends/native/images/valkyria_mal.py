"""Pure-Python decoder for Valkyria MAL 8-bit grayscale RLE mask images."""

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

_MAL_SIGNATURE = b"MICO"
_MAL_SUB_SIGNATURE = b"MSK00"
_MAL_HEADER_SIZE = 0x0E


@register_image_decoder
class ValkyriaMalDecoder(NativeImageDecoder):
    """Decoder for Valkyria MAL RLE-compressed 8-bit grayscale mask images."""

    tag: ClassVar[str] = "MAL"
    description: ClassVar[str] = "Valkyria mask image format"
    extensions: ClassVar[tuple[str, ...]] = ("mal",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid MICO/MSK00 header."""
        if reader.length >= 0 and reader.length < _MAL_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_MAL_HEADER_SIZE)
        return (
            len(header) >= _MAL_HEADER_SIZE
            and header[:4] == _MAL_SIGNATURE
            and header[4:9] == _MAL_SUB_SIGNATURE
        )

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse MAL header metadata and validate image dimensions."""
        reader.seek(0)
        header = reader.read(_MAL_HEADER_SIZE)
        if header[:4] != _MAL_SIGNATURE:
            raise CorruptArchiveError(
                f"MAL: invalid signature {header[:4]!r}, expected {_MAL_SIGNATURE!r}"
            )
        if header[4:9] != _MAL_SUB_SIGNATURE:
            raise CorruptArchiveError(
                f"MAL: invalid sub-signature {header[4:9]!r}, expected {_MAL_SUB_SIGNATURE!r}"
            )
        width, height = struct.unpack_from("<HH", header, 0x0A)
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=8,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode MAL RLE pixel data into a top-down grayscale DecodedImage."""
        meta = self.read_meta(reader)
        total = meta.width * meta.height
        reader.seek(_MAL_HEADER_SIZE)

        pixels = bytearray(total)
        dst = 0
        while dst < total:
            count = reader.read_u16()
            if count > 0x7FFF:
                length = count & 0x7FFF
                if length == 0:
                    raise CorruptArchiveError(
                        f"MAL: zero-length literal packet at pixel {dst}"
                    )
                if dst + length > total:
                    raise CorruptArchiveError(
                        f"MAL: literal packet overflows image buffer "
                        f"({dst} + {length} > {total})"
                    )
                pixels[dst : dst + length] = reader.read(length)
                dst += length
            else:
                if count == 0:
                    raise CorruptArchiveError(
                        f"MAL: zero-length fill packet at pixel {dst}"
                    )
                if dst + count > total:
                    raise CorruptArchiveError(
                        f"MAL: fill packet overflows image buffer "
                        f"({dst} + {count} > {total})"
                    )
                value = reader.read_u8()
                pixels[dst : dst + count] = bytes((value,)) * count
                dst += count

        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="L",
            pixels=bytes(pixels),
        )
