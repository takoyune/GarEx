"""Pure-Python decoder for FC01 (AGSI) TIL tiled image format."""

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

_SIGNATURE = b"TIL0"
_HEADER_SIZE = 0x14
_MIN_EMPTY_LINE_SIZE = 8
_MIN_DATA_LINE_SIZE = 16


@register_image_decoder
class Fc01TilImageDecoder(NativeImageDecoder):
    """Decoder for uncompressed 32-bit BGRA tiled images used by the FC01/AGSI engine."""

    tag: ClassVar[str] = "TIL"
    description: ClassVar[str] = "AGSI tiled image format"
    extensions: ClassVar[tuple[str, ...]] = ("til",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def _read_header(self, reader: BinaryReader) -> tuple[int, int, int, int]:
        reader.seek(0)
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"TIL: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        sig = reader.read(4)
        if sig != _SIGNATURE:
            raise CorruptArchiveError(f"TIL: invalid signature {sig!r}")
        width = reader.read_u32_le()
        height = reader.read_u32_le()
        tile_width = reader.read_i32_le()
        tile_height = reader.read_i32_le()
        validate_image_dimensions(width, height, fmt=self.tag)
        if tile_width <= 0 or tile_height <= 0:
            raise CorruptArchiveError(
                f"TIL: invalid tile dimensions {tile_width}x{tile_height}"
            )
        if tile_width > width or tile_height > height:
            raise CorruptArchiveError(
                f"TIL: tile dimensions {tile_width}x{tile_height} exceed image {width}x{height}"
            )
        return width, height, tile_width, tile_height

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid TIL0 signature."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            sig = reader.read(4)
        except CorruptArchiveError:
            return False
        return sig == _SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 20-byte TIL image header."""
        width, height, _tile_width, _tile_height = self._read_header(reader)
        return ImageMeta(width=width, height=height, bpp=32, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode tiled BGRA32 scanline records into a top-down RGBA DecodedImage."""
        width, height, tile_width, tile_height = self._read_header(reader)
        tile_w = width // tile_width
        tile_h = height // tile_height
        stride = width * 4
        tile_stride = stride * tile_height
        tile_row_bytes = tile_width * 4
        pixels = bytearray(stride * height)

        tile_pos = _HEADER_SIZE
        tile_y = 0
        for _ in range(tile_h):
            tile_x = tile_y
            for _ in range(tile_w):
                dst = tile_x
                for _ in range(tile_height):
                    if reader.length >= 0 and tile_pos + _MIN_EMPTY_LINE_SIZE > reader.length:
                        raise CorruptArchiveError(
                            f"TIL: truncated scanline record at offset 0x{tile_pos:X}"
                        )
                    reader.seek(tile_pos)
                    line_length = reader.read_u32_le()
                    if line_length < _MIN_EMPTY_LINE_SIZE:
                        raise CorruptArchiveError(
                            f"TIL: invalid line_length {line_length} at offset 0x{tile_pos:X}"
                        )
                    next_pos = tile_pos + line_length
                    if reader.length >= 0 and next_pos > reader.length:
                        raise CorruptArchiveError(
                            f"TIL: line_length {line_length} at offset 0x{tile_pos:X} "
                            f"exceeds stream size {reader.length}"
                        )
                    has_data = reader.read_i32_le()
                    if has_data != 0:
                        if line_length < _MIN_DATA_LINE_SIZE:
                            raise CorruptArchiveError(
                                f"TIL: truncated scanline header (line_length={line_length}) "
                                f"at offset 0x{tile_pos:X}"
                            )
                        offset_px = reader.read_i32_le()
                        length_px = reader.read_i32_le()
                        if offset_px < 0 or length_px < 0:
                            raise CorruptArchiveError(
                                f"TIL: negative span offset={offset_px} length={length_px} "
                                f"at offset 0x{tile_pos:X}"
                            )
                        offset = offset_px * 4
                        length = length_px * 4
                        if offset + length > tile_row_bytes:
                            raise CorruptArchiveError(
                                f"TIL: span ({offset_px}, {length_px}) exceeds tile width {tile_width}"
                            )
                        if _MIN_DATA_LINE_SIZE + length > line_length:
                            raise CorruptArchiveError(
                                f"TIL: span data length {length} exceeds line_length {line_length}"
                            )
                        end_dst = dst + offset + length
                        if end_dst > len(pixels):
                            raise CorruptArchiveError(
                                f"TIL: destination write {end_dst} exceeds pixel buffer size {len(pixels)}"
                            )
                        if length > 0:
                            pixels[dst + offset : end_dst] = reader.read(length)
                    tile_pos = next_pos
                    dst += stride
                tile_x += tile_row_bytes
            tile_y += tile_stride

        return DecodedImage(
            width=width,
            height=height,
            mode="RGBA",
            pixels=bgra_to_rgba(bytes(pixels)),
        )
