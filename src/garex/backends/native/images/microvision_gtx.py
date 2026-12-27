"""Pure-Python decoder for MicroVision GTX ('GPC0') image files."""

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

_SIGNATURE = b"GPC0"
_BASE_HEADER_SIZE = 0x40
_V1_SUBHEADER_SIZE = 0x30
_V2_SUBHEADER_SIZE = 0x50
_V2_PIXEL_OFFSET = _BASE_HEADER_SIZE + _V2_SUBHEADER_SIZE  # 0x90
_FLAG_V1 = 0x1000
_FLAG_V2 = 0x2000


@register_image_decoder
class MicroVisionGtxImageDecoder(NativeImageDecoder):
    """Decoder for uncompressed 32-bit BGRA MicroVision GTX ('GPC0') images."""

    tag: ClassVar[str] = "GTX"
    description: ClassVar[str] = "MicroVision image format"
    extensions: ClassVar[tuple[str, ...]] = ("gtx",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def _parse_header(self, reader: BinaryReader) -> tuple[ImageMeta, int]:
        """Parse the common and variant headers, returning (meta, variant_flag)."""
        reader.seek(0)
        if reader.length >= 0 and reader.length < _BASE_HEADER_SIZE:
            raise CorruptArchiveError(
                f"GTX: truncated header ({reader.length} < {_BASE_HEADER_SIZE} bytes)"
            )
        header = reader.read(_BASE_HEADER_SIZE)
        sig = header[:4]
        if sig != _SIGNATURE:
            raise CorruptArchiveError(f"GTX: invalid signature {sig!r}")

        (flags,) = struct.unpack_from("<H", header, 0x0C)
        if flags & _FLAG_V1:
            if reader.remaining() >= 0 and reader.remaining() < _V1_SUBHEADER_SIZE:
                raise CorruptArchiveError(
                    f"GTX: truncated v1 header ({reader.remaining()} < {_V1_SUBHEADER_SIZE} bytes)"
                )
            v1_header = reader.read(_V1_SUBHEADER_SIZE)
            width, height = struct.unpack_from("<HH", v1_header, 0x10)
            validate_image_dimensions(width, height, fmt=self.tag)
            return ImageMeta(width=width, height=height, bpp=32, format=self.tag), _FLAG_V1

        if flags & _FLAG_V2:
            if reader.remaining() >= 0 and reader.remaining() < _V2_SUBHEADER_SIZE:
                raise CorruptArchiveError(
                    f"GTX: truncated v2 header ({reader.remaining()} < {_V2_SUBHEADER_SIZE} bytes)"
                )
            v2_header = reader.read(_V2_SUBHEADER_SIZE)
            width, height, v2_marker = struct.unpack_from("<HHH", v2_header, 0x10)
            if v2_marker != 1:
                raise CorruptArchiveError(
                    f"GTX: unsupported v2 header field at 0x54 ({v2_marker}, expected 1)"
                )
            validate_image_dimensions(width, height, fmt=self.tag)
            return ImageMeta(width=width, height=height, bpp=32, format=self.tag), _FLAG_V2

        raise CorruptArchiveError(f"GTX: unsupported header flags 0x{flags:04X}")

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid GPC0/GTX header."""
        if reader.length >= 0 and reader.length < _BASE_HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            header = reader.read(_BASE_HEADER_SIZE)
        except CorruptArchiveError:
            return False
        if header[:4] != _SIGNATURE:
            return False

        (flags,) = struct.unpack_from("<H", header, 0x0C)
        if flags & _FLAG_V1:
            return reader.length < 0 or reader.length >= _BASE_HEADER_SIZE + _V1_SUBHEADER_SIZE
        if flags & _FLAG_V2:
            if reader.length >= 0 and reader.length < _V2_PIXEL_OFFSET:
                return False
            try:
                v2_header = reader.read(_V2_SUBHEADER_SIZE)
            except CorruptArchiveError:
                return False
            (v2_marker,) = struct.unpack_from("<H", v2_header, 0x14)
            return v2_marker == 1
        return False

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read and validate GTX header metadata without decoding pixels."""
        meta, _ = self._parse_header(reader)
        return meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode top-down BGRA32 pixels (v2) into an RGBA DecodedImage."""
        meta, variant = self._parse_header(reader)
        if variant == _FLAG_V2:
            reader.seek(_V2_PIXEL_OFFSET)
            expected_size = meta.width * meta.height * 4
            remaining = reader.remaining()
            if remaining >= 0 and remaining < expected_size:
                raise CorruptArchiveError(
                    f"GTX: truncated pixel data ({remaining} < {expected_size} bytes)"
                )
            raw_bgra = reader.read(expected_size)
            rgba = bgra_to_rgba(raw_bgra)
            return DecodedImage(
                width=meta.width,
                height=meta.height,
                mode="RGBA",
                pixels=rgba,
            )

        raise NotImplementedError(
            "GTX: v1 format (flags & 0x1000) pixel decoding is not implemented"
        )
