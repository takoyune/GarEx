"""Pure-Python decoder for Risa game platform SYG images."""

from __future__ import annotations

from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr_to_rgb,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_SIGNATURE = b"$SYG"
_HEADER_SIZE = 0x20
_OFFSET_WIDTH = 0x10
_OFFSET_HEIGHT = 0x14
_OFFSET_ALPHA = 0x1C


def _parse_syg_header(reader: BinaryReader, fmt: str) -> tuple[ImageMeta, int]:
    """Read and validate the 32-byte SYG header, returning (meta, alpha_offset)."""
    reader.seek(0)
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
        )
    header = reader.read(_HEADER_SIZE)
    sig = header[:4]
    if sig != _SIGNATURE:
        raise CorruptArchiveError(f"{fmt}: invalid signature {sig!r}")
    width = int.from_bytes(header[_OFFSET_WIDTH : _OFFSET_WIDTH + 4], "little")
    height = int.from_bytes(header[_OFFSET_HEIGHT : _OFFSET_HEIGHT + 4], "little")
    alpha_offset = int.from_bytes(header[_OFFSET_ALPHA : _OFFSET_ALPHA + 4], "little")
    validate_image_dimensions(width, height, fmt=fmt)
    bpp = 24 if alpha_offset == 0 else 32
    return ImageMeta(width=width, height=height, bpp=bpp, format=fmt), alpha_offset


@register_image_decoder
class RisaSygImageDecoder(NativeImageDecoder):
    """Decoder for uncompressed 24-bit BGR and 32-bit BGR+Alpha SYG images."""

    tag: ClassVar[str] = "SYG"
    description: ClassVar[str] = "Risa game platform system image"
    extensions: ClassVar[tuple[str, ...]] = ("syg",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid SYG header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            header = reader.read(_HEADER_SIZE)
        except CorruptArchiveError:
            return False
        if header[:4] != _SIGNATURE:
            return False
        width = int.from_bytes(header[_OFFSET_WIDTH : _OFFSET_WIDTH + 4], "little")
        height = int.from_bytes(header[_OFFSET_HEIGHT : _OFFSET_HEIGHT + 4], "little")
        try:
            validate_image_dimensions(width, height, fmt=self.tag)
        except CorruptArchiveError:
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 32-byte SYG image header."""
        meta, _ = _parse_syg_header(reader, self.tag)
        return meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode top-down BGR24 (and optional separate alpha plane) SYG pixels."""
        meta, alpha_offset = _parse_syg_header(reader, self.tag)
        pixel_count = meta.width * meta.height
        bgr_size = pixel_count * 3

        reader.seek(_HEADER_SIZE)
        remaining = reader.remaining()
        if remaining >= 0 and remaining < bgr_size:
            raise CorruptArchiveError(
                f"{self.tag}: truncated BGR pixel data ({remaining} < {bgr_size} bytes)"
            )
        bgr = reader.read(bgr_size)

        if alpha_offset == 0:
            rgb = bgr_to_rgb(bgr)
            return DecodedImage(
                width=meta.width,
                height=meta.height,
                mode="RGB",
                pixels=rgb,
            )

        alpha_pos = _HEADER_SIZE + alpha_offset
        if reader.length >= 0 and alpha_pos > reader.length:
            raise CorruptArchiveError(
                f"{self.tag}: alpha offset 0x{alpha_pos:X} out of bounds "
                f"(file size {reader.length})"
            )
        reader.seek(alpha_pos)
        alpha_remaining = reader.remaining()
        if alpha_remaining >= 0 and alpha_remaining < pixel_count:
            raise CorruptArchiveError(
                f"{self.tag}: truncated alpha plane ({alpha_remaining} < {pixel_count} bytes)"
            )
        alpha = reader.read(pixel_count)

        rgba = bytearray(pixel_count * 4)
        rgba[0::4] = bgr[2::3]
        rgba[1::4] = bgr[1::3]
        rgba[2::4] = bgr[0::3]
        rgba[3::4] = alpha
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGBA",
            pixels=bytes(rgba),
        )
