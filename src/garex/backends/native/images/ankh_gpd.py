"""Pure-Python native decoder for Ankh GPD images (`GPD/ANKH`).

Reference:
- https://github.com/morkt/GARbro/blob/master/ArcFormats/Ankh/ImageGPD.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr_to_rgb,
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_SIGNATURE = b"gpd\x00"  # 0x00647067 little-endian
_HEADER_READ_SIZE = 0x10


@register_image_decoder
class AnkhGpdDecoder(NativeImageDecoder):
    """Decoder for LZSS-compressed bottom-up BGR24 Ankh GPD images."""

    tag: ClassVar[str] = "GPD/ANKH"
    description: ClassVar[str] = "Ankh image format"
    extensions: ClassVar[tuple[str, ...]] = ("gpd",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def _parse_header(self, reader: BinaryReader) -> tuple[ImageMeta, int]:
        reader.seek(0)
        header = reader.read(_HEADER_READ_SIZE)
        if header[:4] != _SIGNATURE:
            raise CorruptArchiveError("GPD/ANKH: invalid signature")
        width, height, flag = struct.unpack_from("<IIi", header, 4)
        validate_image_dimensions(width, height, fmt=self.tag)
        header_size = 12 if flag != 0 else 16
        meta = ImageMeta(
            width=width,
            height=height,
            bpp=24,
            format=self.tag,
        )
        return meta, header_size

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream starts with a valid GPD/ANKH header."""
        if reader.length >= 0 and reader.length < _HEADER_READ_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HEADER_READ_SIZE)
        if len(header) < _HEADER_READ_SIZE or header[:4] != _SIGNATURE:
            return False
        width, height = struct.unpack_from("<II", header, 4)
        return width > 0 and height > 0

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read GPD/ANKH header metadata and validate dimensions."""
        meta, _ = self._parse_header(reader)
        return meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode an LZSS-compressed bottom-up BGR24 GPD image to RGB24."""
        meta, header_size = self._parse_header(reader)
        expected_bytes = meta.width * meta.height * 3
        reader.seek(header_size)
        remaining = reader.remaining()
        if remaining >= 0 and remaining == 0:
            raise CorruptArchiveError("GPD/ANKH: empty compressed pixel stream")
        compressed = reader.read_all() if remaining < 0 else reader.read(remaining)
        if not compressed:
            raise CorruptArchiveError("GPD/ANKH: empty compressed pixel stream")
        raw_bgr = decompress_lzss(compressed, expected_bytes)
        if len(raw_bgr) < expected_bytes:
            raise CorruptArchiveError(
                f"GPD/ANKH: truncated decompressed pixel data ({len(raw_bgr)} < {expected_bytes})"
            )
        rgb_bottom_up = bgr_to_rgb(raw_bgr)
        rgb_top_down = flip_rows(rgb_bottom_up, meta.width, meta.height, 3)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGB",
            pixels=rgb_top_down,
            offset_x=meta.offset_x,
            offset_y=meta.offset_y,
        )
