"""Pure-Python decoder for KScript KSL (KSLM) 8-bit grayscale images."""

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

_KSL_SIGNATURE = b"KSLM"
_KSL_HEADER_SIZE = 0x14


@register_image_decoder
class KScriptKslDecoder(NativeImageDecoder):
    """Decoder for KScript engine KSLM XOR-obfuscated 8-bit grayscale images."""

    tag: ClassVar[str] = "KSL"
    description: ClassVar[str] = "KScript grayscale image format"
    extensions: ClassVar[tuple[str, ...]] = ("ksl",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def _parse_header(self, reader: BinaryReader) -> tuple[int, int, int, int]:
        """Parse and validate KSL header.

        Returns `(width, height, key, data_length)`.
        """
        if reader.length >= 0 and reader.length < _KSL_HEADER_SIZE:
            raise CorruptArchiveError(
                f"KSL: truncated header: need {_KSL_HEADER_SIZE} bytes, have {reader.length}"
            )
        reader.seek(0)
        header = reader.read(_KSL_HEADER_SIZE)
        if len(header) < _KSL_HEADER_SIZE:
            raise CorruptArchiveError(
                f"KSL: truncated header: need {_KSL_HEADER_SIZE} bytes, have {len(header)}"
            )
        if header[:4] != _KSL_SIGNATURE:
            raise CorruptArchiveError(
                f"KSL: invalid signature {header[:4]!r}, expected {_KSL_SIGNATURE!r}"
            )
        key = header[4] ^ header[5]
        data_length, width, height = struct.unpack_from("<iII", header, 8)
        validate_image_dimensions(width, height, fmt=self.tag)
        pixel_count = width * height
        if data_length < 0:
            raise CorruptArchiveError(f"KSL: negative data length {data_length}")
        if data_length < pixel_count:
            raise CorruptArchiveError(
                f"KSL: data length {data_length} smaller than required {pixel_count}"
            )
        return width, height, key, data_length

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid KSLM header signature."""
        if reader.length >= 0 and reader.length < _KSL_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_KSL_HEADER_SIZE)
        return len(header) >= _KSL_HEADER_SIZE and header[:4] == _KSL_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse KSL header metadata and validate image dimensions."""
        width, height, _key, _data_length = self._parse_header(reader)
        return ImageMeta(
            width=width,
            height=height,
            bpp=8,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode KSL pixel payload into a top-down grayscale DecodedImage."""
        width, height, key, data_length = self._parse_header(reader)
        pixel_count = width * height
        if reader.length >= 0 and reader.length - _KSL_HEADER_SIZE < data_length:
            raise CorruptArchiveError(
                f"KSL: truncated pixel data: need {data_length} bytes, "
                f"have {max(0, reader.length - _KSL_HEADER_SIZE)}"
            )
        reader.seek(_KSL_HEADER_SIZE)
        raw = reader.read(pixel_count)
        if len(raw) < pixel_count:
            raise CorruptArchiveError(
                f"KSL: truncated pixel data: need {pixel_count} bytes, have {len(raw)}"
            )
        pixels = raw if key == 0 else bytes(b ^ key for b in raw)
        return DecodedImage(
            width=width,
            height=height,
            mode="L",
            pixels=pixels,
        )
