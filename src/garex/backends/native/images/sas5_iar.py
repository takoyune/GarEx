"""Pure-Python decoder for SAS5 IAR/IMAGE intermediate image containers."""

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

_SIGNATURE = b"IAR\x00"
_ENGINE_TAG = b"SAS5"
_HEADER_SIZE = 0x28
_SUPPORTED_BPP = (8, 24, 32)
_PALETTE_ENTRIES = 0x100
_MAX_PALETTE_PARSE_SIZE = 0x400


def _read_and_validate_header(
    reader: BinaryReader,
    *,
    fmt: str,
) -> tuple[int, int, int, int, int, int, int, int]:
    """Read and validate the 0x28-byte IAR/IMAGE header fields."""
    reader.seek(0)
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
        )
    header = reader.read(_HEADER_SIZE)
    if header[:4] != _SIGNATURE:
        raise CorruptArchiveError(f"{fmt}: invalid signature {header[:4]!r}")
    if header[4:8] != _ENGINE_TAG:
        raise CorruptArchiveError(f"{fmt}: invalid engine tag {header[4:8]!r}")

    width, height, raw_ox, raw_oy, bpp, stride, palette_size, image_size = (
        struct.unpack_from("<IIiiiiii", header, 0x08)
    )
    validate_image_dimensions(width, height, fmt=fmt)

    if bpp not in _SUPPORTED_BPP:
        raise CorruptArchiveError(f"{fmt}: unsupported bpp {bpp}")
    channels = bpp // 8
    row_bytes = width * channels
    if stride < row_bytes:
        raise CorruptArchiveError(
            f"{fmt}: invalid stride {stride} (minimum {row_bytes} for {width}px @ {bpp}bpp)"
        )
    if palette_size < 0:
        raise CorruptArchiveError(f"{fmt}: negative palette size {palette_size}")
    if image_size < 0:
        raise CorruptArchiveError(f"{fmt}: negative image size {image_size}")

    min_image_size = stride * (height - 1) + row_bytes
    if image_size < min_image_size:
        raise CorruptArchiveError(
            f"{fmt}: image size {image_size} too small for {width}x{height} "
            f"(minimum {min_image_size} bytes)"
        )

    return width, height, -raw_ox, -raw_oy, bpp, stride, palette_size, image_size


def _parse_palette_bgra(palette_data: bytes, *, fmt: str) -> bytes:
    """Convert raw IAR palette bytes into a 256-entry BGRA32 palette buffer."""
    effective_size = min(_MAX_PALETTE_PARSE_SIZE, len(palette_data))
    color_size = effective_size // _PALETTE_ENTRIES
    if color_size < 3:
        raise CorruptArchiveError(
            f"{fmt}: invalid palette size {len(palette_data)} "
            f"(color entry size {color_size} < 3)"
        )
    out = bytearray(_PALETTE_ENTRIES * 4)
    for i in range(_PALETTE_ENTRIES):
        src = i * color_size
        dst = i * 4
        out[dst] = palette_data[src]
        out[dst + 1] = palette_data[src + 1]
        out[dst + 2] = palette_data[src + 2]
        out[dst + 3] = 0xFF
    return bytes(out)


def _strip_stride(pixels: bytes, width: int, height: int, channels: int, stride: int) -> bytes:
    """Pack strided rows into a contiguous top-down buffer."""
    row_bytes = width * channels
    if stride == row_bytes:
        return pixels[: row_bytes * height]
    out = bytearray(row_bytes * height)
    for y in range(height):
        src = y * stride
        dst = y * row_bytes
        out[dst : dst + row_bytes] = pixels[src : src + row_bytes]
    return bytes(out)


@register_image_decoder
class Sas5IarImageDecoder(NativeImageDecoder):
    """Decoder for SAS5 IAR/IMAGE uncompressed intermediate image format."""

    tag: ClassVar[str] = "IAR/IMAGE"
    description: ClassVar[str] = "SAS5 engine compressed image format"
    extensions: ClassVar[tuple[str, ...]] = ()
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the IAR\\x00SAS5 header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            header = reader.read(8)
        except CorruptArchiveError:
            return False
        return header[:4] == _SIGNATURE and header[4:8] == _ENGINE_TAG

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate metadata from the 0x28-byte IAR/IMAGE header."""
        width, height, offset_x, offset_y, bpp, _, _, _ = _read_and_validate_header(
            reader, fmt=self.tag
        )
        return ImageMeta(
            width=width,
            height=height,
            bpp=bpp,
            format=self.tag,
            offset_x=offset_x,
            offset_y=offset_y,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode IAR/IMAGE pixel data into a top-down DecodedImage."""
        width, height, offset_x, offset_y, bpp, stride, palette_size, image_size = (
            _read_and_validate_header(reader, fmt=self.tag)
        )
        reader.seek(_HEADER_SIZE)
        remaining = reader.remaining()
        total_needed = palette_size + image_size
        if remaining >= 0 and remaining < total_needed:
            raise CorruptArchiveError(
                f"{self.tag}: truncated payload ({remaining} < {total_needed} bytes)"
            )

        palette_data = reader.read(palette_size) if palette_size > 0 else b""
        pixels = reader.read(image_size)

        if bpp == 32:
            packed = _strip_stride(pixels, width, height, 4, stride)
            return DecodedImage(
                width=width,
                height=height,
                mode="RGBA",
                pixels=bgra_to_rgba(packed),
                offset_x=offset_x,
                offset_y=offset_y,
            )

        if bpp == 24:
            packed = _strip_stride(pixels, width, height, 3, stride)
            return DecodedImage(
                width=width,
                height=height,
                mode="RGB",
                pixels=bgr_to_rgb(packed),
                offset_x=offset_x,
                offset_y=offset_y,
            )

        if palette_size == 0:
            packed = _strip_stride(pixels, width, height, 1, stride)
            return DecodedImage(
                width=width,
                height=height,
                mode="L",
                pixels=packed,
                offset_x=offset_x,
                offset_y=offset_y,
            )

        palette_bgra = _parse_palette_bgra(palette_data, fmt=self.tag)
        rgb = apply_palette_indexed(
            pixels,
            palette_bgra,
            width=width,
            height=height,
            stride=stride,
            has_alpha=False,
        )
        return DecodedImage(
            width=width,
            height=height,
            mode="RGB",
            pixels=rgb,
            offset_x=offset_x,
            offset_y=offset_y,
        )
