"""Pure-Python decoder for GsPack GsPIC images.

Reference:
- https://github.com/morkt/GARbro/blob/master/ArcFormats/GsPack/ImageGS.cs
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    apply_palette_indexed,
    bgr565_to_rgb,
    bgr_to_rgb,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_GSPIC_SIGNATURE = 0x00040000
_MIN_HEADER_SIZE = 0x20
_EXT_HEADER_SIZE = 0x2C
_PALETTE_ENTRIES = 256
_PALETTE_SIZE = _PALETTE_ENTRIES * 4
_SUPPORTED_BPPS = (8, 16, 24, 32)


@dataclass(frozen=True)
class _GsPicHeader:
    packed_size: int
    unpacked_size: int
    header_size: int
    width: int
    height: int
    bpp: int
    extra: int
    offset_x: int
    offset_y: int


def _parse_header(reader: BinaryReader, fmt: str) -> _GsPicHeader:
    """Read and validate a GsPIC header."""
    if reader.length >= 0 and reader.length < _MIN_HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: file too short ({reader.length} bytes, need at least {_MIN_HEADER_SIZE})"
        )

    reader.seek(0)
    raw = reader.read(_MIN_HEADER_SIZE)
    sig, packed_size, unpacked_size, header_size, _reserved, width, height, bpp = struct.unpack(
        "<IIIIIIIi", raw
    )
    if sig != _GSPIC_SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid signature 0x{sig:08X}, expected 0x{_GSPIC_SIGNATURE:08X}"
        )

    if header_size < _MIN_HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: header_size {header_size} is smaller than minimum {_MIN_HEADER_SIZE}"
        )
    if reader.length >= 0:
        if header_size >= reader.length:
            raise CorruptArchiveError(
                f"{fmt}: header_size {header_size} >= file length {reader.length}"
            )
        if packed_size + header_size > reader.length:
            raise CorruptArchiveError(
                f"{fmt}: payload range [{header_size}, {header_size + packed_size}) "
                f"exceeds file length {reader.length}"
            )
    if packed_size == 0:
        raise CorruptArchiveError(f"{fmt}: packed_size must be greater than 0")

    validate_image_dimensions(width, height, fmt=fmt)

    if bpp not in _SUPPORTED_BPPS:
        raise CorruptArchiveError(f"{fmt}: unsupported bit depth {bpp}")

    extra = 0
    offset_x = 0
    offset_y = 0
    if header_size >= _EXT_HEADER_SIZE:
        extra, offset_x, offset_y = struct.unpack("<iii", reader.read(12))

    return _GsPicHeader(
        packed_size=packed_size,
        unpacked_size=unpacked_size,
        header_size=header_size,
        width=width,
        height=height,
        bpp=bpp,
        extra=extra,
        offset_x=offset_x,
        offset_y=offset_y,
    )


@register_image_decoder
class GsPackPicDecoder(NativeImageDecoder):
    """Decoder for GsPack GsPIC (LZSS-compressed) images."""

    tag: ClassVar[str] = "GsPIC"
    description: ClassVar[str] = "GsPack image format"
    extensions: ClassVar[tuple[str, ...]] = ("pic",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid GsPIC signature and bounds."""
        if reader.length >= 0 and reader.length < _MIN_HEADER_SIZE:
            return False
        reader.seek(0)
        head = reader.peek(16)
        if len(head) < 16:
            return False
        sig, packed_size, _unpacked_size, header_size = struct.unpack("<IIII", head)
        if sig != _GSPIC_SIGNATURE or header_size < _MIN_HEADER_SIZE or packed_size == 0:
            return False
        if reader.length >= 0 and (
            header_size >= reader.length or packed_size + header_size > reader.length
        ):
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate GsPIC header metadata without decompressing pixels."""
        header = _parse_header(reader, self.tag)
        return ImageMeta(
            width=header.width,
            height=header.height,
            bpp=header.bpp,
            format=self.tag,
            offset_x=header.offset_x,
            offset_y=header.offset_y,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decompress and decode a GsPIC image into a top-down DecodedImage."""
        header = _parse_header(reader, self.tag)
        stride = header.width * (header.bpp // 8)
        pixel_size = stride * header.height
        palette_size = _PALETTE_SIZE if header.bpp == 8 else 0
        expected_size = palette_size + pixel_size

        if header.unpacked_size != 0 and header.unpacked_size < expected_size:
            raise CorruptArchiveError(
                f"{self.tag}: unpacked_size {header.unpacked_size} < expected {expected_size}"
            )

        reader.seek(header.header_size)
        compressed = reader.read(header.packed_size)
        payload = decompress_lzss(compressed, uncompressed_size=expected_size)
        if len(payload) < expected_size:
            raise CorruptArchiveError(
                f"{self.tag}: decompressed payload too short ({len(payload)} < {expected_size})"
            )

        if header.bpp == 8:
            palette_bgrx = payload[:_PALETTE_SIZE]
            indices = payload[_PALETTE_SIZE : _PALETTE_SIZE + pixel_size]
            pixels = apply_palette_indexed(
                indices,
                palette_bgrx,
                width=header.width,
                height=header.height,
                stride=stride,
                has_alpha=False,
            )
            mode = "RGB"
        elif header.bpp == 16:
            pixels = bgr565_to_rgb(payload[:pixel_size])
            mode = "RGB"
        elif header.bpp == 24:
            pixels = bgr_to_rgb(payload[:pixel_size])
            mode = "RGB"
        else:  # 32 bpp
            raw_pixels = payload[:pixel_size]
            has_alpha = header.extra != 0 and any(
                raw_pixels[i] != 0 for i in range(3, pixel_size, 4)
            )
            pixels = bgra_to_rgba(raw_pixels, force_opaque=not has_alpha)
            mode = "RGBA"

        return DecodedImage(
            width=header.width,
            height=header.height,
            mode=mode,
            pixels=pixels,
            offset_x=header.offset_x,
            offset_y=header.offset_y,
        )
