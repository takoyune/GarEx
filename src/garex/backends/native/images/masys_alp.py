"""Pure-Python decoder for Masys ALP/MEGU 8-bit grayscale alpha bitmaps.

Reference:
    https://github.com/morkt/GARbro/blob/master/ArcFormats/Masys/ImageALP.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_PIXELS,
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_ALP_SIGNATURE = b"ALPd"
_HEADER_SIZE = 0x15


@register_image_decoder
class MasysAlpDecoder(NativeImageDecoder):
    """Decoder for Masys Enhanced Game Unit RLE-compressed 8-bit alpha bitmaps."""

    tag: ClassVar[str] = "ALP/MEGU"
    description: ClassVar[str] = "Masys alpha channel bitmap"
    extensions: ClassVar[tuple[str, ...]] = ("alp",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid ALP/MEGU header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HEADER_SIZE)
        return (
            len(header) >= _HEADER_SIZE
            and header[:4] == _ALP_SIGNATURE
            and header[4] == 0
        )

    def _parse_header(self, reader: BinaryReader) -> tuple[ImageMeta, int]:
        """Parse and validate the ALP/MEGU header, returning (meta, unpacked_size)."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: stream too short ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        reader.seek(0)
        header = reader.read(_HEADER_SIZE)
        if header[:4] != _ALP_SIGNATURE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid signature {header[:4]!r}, expected {_ALP_SIGNATURE!r}"
            )
        if header[4] != 0:
            raise CorruptArchiveError(
                f"{self.tag}: unsupported header flag 0x{header[4]:02X}, expected 0x00"
            )
        width, height = struct.unpack_from("<II", header, 5)
        validate_image_dimensions(width, height, fmt=self.tag)
        (unpacked_size,) = struct.unpack_from("<I", header, 0x11)
        pixel_count = width * height
        if unpacked_size < pixel_count:
            raise CorruptArchiveError(
                f"{self.tag}: unpacked size {unpacked_size} < expected pixel count {pixel_count}"
            )
        if unpacked_size > MAX_IMAGE_PIXELS:
            raise CorruptArchiveError(
                f"{self.tag}: unpacked size {unpacked_size} exceeds limit {MAX_IMAGE_PIXELS}"
            )
        meta = ImageMeta(
            width=width,
            height=height,
            bpp=8,
            format=self.tag,
        )
        return meta, unpacked_size

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse ALP/MEGU header metadata and validate image dimensions."""
        meta, _ = self._parse_header(reader)
        return meta

    def _unpack(self, reader: BinaryReader, unpacked_size: int) -> bytes:
        """Decode the RLE-compressed grayscale alpha stream starting at current position."""
        output = bytearray(unpacked_size)
        dst = 0
        while dst < unpacked_size:
            if reader.length >= 0 and reader.remaining() == 0:
                break
            ctl = reader.read_u8()
            val = ((ctl & 0x7F) * 0xFF // 0x40) & 0xFF
            if ctl & 0x80:
                count = reader.read_u16_le()
                if dst + count > unpacked_size:
                    raise CorruptArchiveError(
                        f"{self.tag}: RLE run overflows output buffer "
                        f"({dst} + {count} > {unpacked_size})"
                    )
                if count:
                    output[dst : dst + count] = bytes((val,)) * count
                    dst += count
            else:
                output[dst] = val
                dst += 1
        return bytes(output)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode an ALP/MEGU image into a top-down mode 'L' DecodedImage."""
        meta, unpacked_size = self._parse_header(reader)
        reader.seek(_HEADER_SIZE)
        raw = self._unpack(reader, unpacked_size)
        pixel_count = meta.width * meta.height
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="L",
            pixels=raw[:pixel_count],
        )
