"""Pure-Python decoder for Softpal engine BPIC images."""

from __future__ import annotations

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

_SIGNATURE = b"BPIC"
_HEADER_SIZE = 0x10
_PIXEL_SIZE_TO_MODE: dict[int, str] = {
    1: "L",
    3: "RGB",
    4: "RGBA",
}


@register_image_decoder
class SoftpalBpicImageDecoder(NativeImageDecoder):
    """Decoder for uncompressed 8/24/32-bit BPIC images used by Softpal."""

    tag: ClassVar[str] = "BPIC"
    description: ClassVar[str] = "Softpal engine image format"
    extensions: ClassVar[tuple[str, ...]] = ("bpic",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid BPIC header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            header = reader.read(_HEADER_SIZE)
        except CorruptArchiveError:
            return False
        if header[:4] != _SIGNATURE:
            return False
        pixel_size = int.from_bytes(header[12:16], "little", signed=True)
        return pixel_size in _PIXEL_SIZE_TO_MODE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 16-byte BPIC image header."""
        reader.seek(0)
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"BPIC: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        sig = reader.read(4)
        if sig != _SIGNATURE:
            raise CorruptArchiveError(f"BPIC: invalid signature {sig!r}")
        width = reader.read_u32_le()
        height = reader.read_u32_le()
        pixel_size = reader.read_i32_le()
        if pixel_size not in _PIXEL_SIZE_TO_MODE:
            raise CorruptArchiveError(
                f"BPIC: unsupported pixel_size {pixel_size} (expected 1, 3, or 4)"
            )
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=pixel_size * 8,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode top-down BPIC pixels into a DecodedImage (L, RGB, or RGBA)."""
        meta = self.read_meta(reader)
        pixel_size = meta.bpp // 8
        mode = _PIXEL_SIZE_TO_MODE[pixel_size]
        expected_size = meta.width * meta.height * pixel_size
        reader.seek(_HEADER_SIZE)
        remaining = reader.remaining()
        if remaining >= 0 and remaining < expected_size:
            raise CorruptArchiveError(
                f"BPIC: truncated pixel data ({remaining} < {expected_size} bytes)"
            )
        # File stores RGB / RGBA / Gray8 directly (reference swaps R<->B for BGR/BGRA).
        pixels = reader.read(expected_size)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode=mode,
            pixels=pixels,
        )
