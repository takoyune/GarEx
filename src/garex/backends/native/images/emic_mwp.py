"""Pure-Python decoder for Emic engine MWP/TEYL (.mwp / .bmp) images."""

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

_SIGNATURES: frozenset[bytes] = frozenset({b"MWP\x10", b"TEYL"})
_HEADER_SIZE = 12


@register_image_decoder
class EmicMwpImageDecoder(NativeImageDecoder):
    """Decoder for uncompressed 32-bit BGRA bitmaps used by the Emic engine."""

    tag: ClassVar[str] = "MWP"
    description: ClassVar[str] = "Emic engine bitmap"
    extensions: ClassVar[tuple[str, ...]] = ("mwp", "bmp")
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid MWP or TEYL signature."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            sig = reader.read(4)
        except CorruptArchiveError:
            return False
        return sig in _SIGNATURES

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 12-byte MWP image header."""
        reader.seek(0)
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"MWP: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        sig = reader.read(4)
        if sig not in _SIGNATURES:
            raise CorruptArchiveError(f"MWP: invalid signature {sig!r}")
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
                f"MWP: truncated pixel data ({remaining} < {expected_size} bytes)"
            )
        raw_bgra = reader.read(expected_size)
        rgba = bgra_to_rgba(raw_bgra)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGBA",
            pixels=rgba,
        )
