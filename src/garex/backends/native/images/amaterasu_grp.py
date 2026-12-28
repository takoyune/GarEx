"""Pure-Python decoder for Amaterasu GRP (.grp) bitmap images."""

from __future__ import annotations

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

_SIGNATURE = b"GRP\x00"
_HEADER_SIZE = 0x0C
_BPP = 32
_CHANNELS = 4


@register_image_decoder
class AmaterasuGrpImageDecoder(NativeImageDecoder):
    """Decoder for uncompressed bottom-up 32-bit BGRA Amaterasu GRP images."""

    tag: ClassVar[str] = "GRP"
    description: ClassVar[str] = "Muv-Luv Amaterasu Translation RGB bitmap"
    extensions: ClassVar[tuple[str, ...]] = ("grp",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid GRP header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            sig = reader.read(4)
            if sig != _SIGNATURE:
                return False
            reader.seek(8)
            width = reader.read_u16_le()
            height = reader.read_u16_le()
        except CorruptArchiveError:
            return False
        if width <= 0 or height <= 0:
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 12-byte GRP image header."""
        reader.seek(0)
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"GRP: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        sig = reader.read(4)
        if sig != _SIGNATURE:
            raise CorruptArchiveError(f"GRP: invalid signature {sig!r}")
        offset_x = reader.read_i16_le()
        offset_y = reader.read_i16_le()
        width = reader.read_u16_le()
        height = reader.read_u16_le()
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=_BPP,
            format=self.tag,
            offset_x=offset_x,
            offset_y=offset_y,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode bottom-up BGRA32 pixels into a top-down RGBA DecodedImage."""
        meta = self.read_meta(reader)
        expected_size = meta.width * meta.height * _CHANNELS
        reader.seek(_HEADER_SIZE)
        remaining = reader.remaining()
        if remaining >= 0 and remaining < expected_size:
            raise CorruptArchiveError(
                f"GRP: truncated pixel data ({remaining} < {expected_size} bytes)"
            )
        raw_bgra = reader.read(expected_size)
        top_down_bgra = flip_rows(raw_bgra, meta.width, meta.height, _CHANNELS)
        rgba = bgra_to_rgba(top_down_bgra)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGBA",
            pixels=rgba,
            offset_x=meta.offset_x,
            offset_y=meta.offset_y,
        )
