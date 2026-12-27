"""Pure-Python decoder for Ankh MSK/ANKH 8-bit grayscale images.

Reference:
    https://github.com/morkt/GARbro/blob/master/ArcFormats/Ankh/ImageMSK.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_MSK_SIGNATURE = b"msk\x00"
_MIN_HEADER_SIZE = 0x10
_SHORT_HEADER_SIZE = 0x0C


@register_image_decoder
class AnkhMskDecoder(NativeImageDecoder):
    """Decoder for Ankh LZSS-compressed bottom-up 8-bit grayscale MSK images."""

    tag: ClassVar[str] = "MSK/ANKH"
    description: ClassVar[str] = "Ankh bitmap format"
    extensions: ClassVar[tuple[str, ...]] = ("msk",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid MSK/ANKH signature."""
        if reader.length >= 0 and reader.length < _MIN_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_MIN_HEADER_SIZE)
        return len(header) >= _MIN_HEADER_SIZE and header[:4] == _MSK_SIGNATURE

    def _parse_header(self, reader: BinaryReader) -> tuple[ImageMeta, int]:
        """Parse and validate the MSK/ANKH header, returning (meta, data_offset)."""
        if reader.length >= 0 and reader.length < _MIN_HEADER_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: stream too short ({reader.length} < {_MIN_HEADER_SIZE} bytes)"
            )
        reader.seek(0)
        header = reader.read(_MIN_HEADER_SIZE)
        if header[:4] != _MSK_SIGNATURE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid signature {header[:4]!r}, expected {_MSK_SIGNATURE!r}"
            )
        width, height, flag = struct.unpack_from("<III", header, 4)
        validate_image_dimensions(width, height, fmt=self.tag)
        header_size = _SHORT_HEADER_SIZE if flag != 0 else _MIN_HEADER_SIZE
        meta = ImageMeta(
            width=width,
            height=height,
            bpp=8,
            format=self.tag,
        )
        return meta, header_size

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse MSK/ANKH header metadata and validate image dimensions."""
        meta, _ = self._parse_header(reader)
        return meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode LZSS-compressed bottom-up MSK/ANKH pixels into top-down mode 'L'."""
        meta, header_size = self._parse_header(reader)
        if reader.length >= 0 and reader.length <= header_size:
            raise CorruptArchiveError(
                f"{self.tag}: missing compressed pixel payload at offset {header_size}"
            )
        pixel_count = meta.width * meta.height
        reader.seek(header_size)
        compressed = reader.read(reader.length - header_size)
        raw_pixels = decompress_lzss(
            compressed,
            uncompressed_size=pixel_count,
            frame_size=0x1000,
            frame_init_pos=0xFEE,
            frame_fill=0,
        )
        if len(raw_pixels) < pixel_count:
            raise CorruptArchiveError(
                f"{self.tag}: truncated LZSS pixel data: got {len(raw_pixels)} bytes, "
                f"expected {pixel_count}"
            )
        pixels = flip_rows(raw_pixels, meta.width, meta.height, 1)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="L",
            pixels=pixels,
        )
