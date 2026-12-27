"""Pure-Python decoder for G2 engine BGRA (.argb / .arg) images."""

from __future__ import annotations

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

_SIGNATURE = b"BGRA"
_CHANNEL_LAYOUT_BGRA32 = 0x08080808
_HEADER_SIZE = 0x10


@register_image_decoder
class G2BgraImageDecoder(NativeImageDecoder):
    """Decoder for uncompressed 32-bit BGRA images used by the G2 engine."""

    tag: ClassVar[str] = "BGRA"
    description: ClassVar[str] = "G2 engine image format"
    extensions: ClassVar[tuple[str, ...]] = ("argb", "arg")
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid BGRA header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            header = reader.read(8)
        except CorruptArchiveError:
            return False
        if header[:4] != _SIGNATURE:
            return False
        layout = int.from_bytes(header[4:8], "little")
        return layout == _CHANNEL_LAYOUT_BGRA32

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 16-byte BGRA image header."""
        reader.seek(0)
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"BGRA: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        sig = reader.read(4)
        if sig != _SIGNATURE:
            raise CorruptArchiveError(f"BGRA: invalid signature {sig!r}")
        layout = reader.read_u32_le()
        if layout != _CHANNEL_LAYOUT_BGRA32:
            raise CorruptArchiveError(
                f"BGRA: unsupported channel layout 0x{layout:08X} "
                f"(expected 0x{_CHANNEL_LAYOUT_BGRA32:08X})"
            )
        width = reader.read_u32_le()
        height = reader.read_u32_le()
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(width=width, height=height, bpp=32, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode top-down BGRA32 pixels into an RGBA DecodedImage."""
        meta = self.read_meta(reader)
        expected_size = meta.width * meta.height * 4
        reader.seek(_HEADER_SIZE)
        remaining = reader.remaining()
        if remaining >= 0 and remaining < expected_size:
            raise CorruptArchiveError(
                f"BGRA: truncated pixel data ({remaining} < {expected_size} bytes)"
            )
        raw_bgra = reader.read(expected_size)
        rgba = bgra_to_rgba(raw_bgra)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGBA",
            pixels=rgba,
        )
