"""Pure-Python decoder for Digital Works TX texture image format."""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    apply_palette_indexed,
    bgr_to_rgb,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_SIGNATURE = b"TX"
_HEADER_SIZE = 0x10
_BLOCK_SIZE = 256
_PALETTE_ENTRIES = 0x100
_PALETTE_SIZE = _PALETTE_ENTRIES * 4


@register_image_decoder
class DigitalWorksTxImageDecoder(NativeImageDecoder):
    """Decoder for uncompressed 256x256 block-tiled Digital Works TX textures."""

    tag: ClassVar[str] = "TX"
    description: ClassVar[str] = "Digital Works texture format"
    extensions: ClassVar[tuple[str, ...]] = ("tmx", "tx")
    aliases: ClassVar[tuple[str, ...]] = ()

    def _read_header(self, reader: BinaryReader) -> tuple[int, int, int, int, int]:
        reader.seek(0)
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"TX: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        header = reader.read(_HEADER_SIZE)
        if header[:2] != _SIGNATURE:
            raise CorruptArchiveError(f"TX: invalid signature {header[:2]!r}")
        bytes_per_pixel = header[6]
        if bytes_per_pixel < 1 or bytes_per_pixel > 4:
            raise CorruptArchiveError(
                f"TX: invalid bytes per pixel {bytes_per_pixel} (expected 1..4)"
            )
        w_blocks, h_blocks = struct.unpack_from("<HH", header, 2)
        width = w_blocks * _BLOCK_SIZE
        height = h_blocks * _BLOCK_SIZE
        validate_image_dimensions(width, height, fmt=self.tag)
        return width, height, bytes_per_pixel, w_blocks, h_blocks

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid TX texture header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            header = reader.read(_HEADER_SIZE)
        except CorruptArchiveError:
            return False
        if header[:2] != _SIGNATURE:
            return False
        bytes_per_pixel = header[6]
        if bytes_per_pixel < 1 or bytes_per_pixel > 4:
            return False
        w_blocks, h_blocks = struct.unpack_from("<HH", header, 2)
        return w_blocks > 0 and h_blocks > 0

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 16-byte TX texture header."""
        width, height, bytes_per_pixel, _w_blocks, _h_blocks = self._read_header(reader)
        return ImageMeta(
            width=width,
            height=height,
            bpp=bytes_per_pixel * 8,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode block-tiled TX texture pixels into a top-down DecodedImage."""
        width, height, bytes_per_pixel, w_blocks, h_blocks = self._read_header(reader)
        if bytes_per_pixel == 2:
            raise CorruptArchiveError(
                "TX: unsupported 16-bit pixel format (bytes_per_pixel=2)"
            )

        block_stride = _BLOCK_SIZE * bytes_per_pixel
        stride = width * bytes_per_pixel
        pixel_bytes = stride * height
        palette_bytes = _PALETTE_SIZE if bytes_per_pixel == 1 else 0
        if reader.length >= 0 and _HEADER_SIZE + pixel_bytes + palette_bytes > reader.length:
            raise CorruptArchiveError(
                f"TX: truncated image data ({reader.length} < "
                f"{_HEADER_SIZE + pixel_bytes + palette_bytes} bytes)"
            )

        reader.seek(_HEADER_SIZE)
        pixels = bytearray(pixel_bytes)
        dst_row = 0
        for _ in range(h_blocks):
            dst_col = dst_row
            for _ in range(w_blocks):
                dst = dst_col
                for _ in range(_BLOCK_SIZE):
                    row_data = reader.read(block_stride)
                    pixels[dst : dst + block_stride] = row_data
                    dst += stride
                dst_col += block_stride
            dst_row += stride * _BLOCK_SIZE

        if bytes_per_pixel == 1:
            palette_bgra = reader.read(_PALETTE_SIZE)
            rgba = apply_palette_indexed(
                bytes(pixels),
                palette_bgra,
                width=width,
                height=height,
                stride=stride,
                has_alpha=True,
            )
            return DecodedImage(width=width, height=height, mode="RGBA", pixels=rgba)
        if bytes_per_pixel == 3:
            return DecodedImage(
                width=width,
                height=height,
                mode="RGB",
                pixels=bgr_to_rgb(bytes(pixels)),
            )
        return DecodedImage(
            width=width,
            height=height,
            mode="RGBA",
            pixels=bgra_to_rgba(bytes(pixels)),
        )
