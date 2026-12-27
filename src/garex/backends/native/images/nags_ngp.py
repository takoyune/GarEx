"""Pure-Python decoder for NAGS engine NGP images."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import (
    DEFAULT_MAX_DECOMPRESS_SIZE,
    BinaryReader,
    safe_zlib_decompress,
)
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr_to_rgb,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_NGP_SIGNATURE = b"NGP "
_NGP_HEADER_SIZE = 0x104
_NGP_META_OFFSET = 0x12
_NGP_UNPACKED_OFFSET = 0x100
_SUPPORTED_BPPS = (8, 24, 32)


@dataclass(frozen=True)
class _NgpHeader:
    width: int
    height: int
    bpp: int
    packed_size: int
    unpacked_size: int


def _parse_header(reader: BinaryReader, fmt: str) -> _NgpHeader:
    """Read and validate the 0x104-byte NGP header."""
    if reader.length >= 0 and reader.length < _NGP_HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: truncated header ({reader.length} bytes, need at least {_NGP_HEADER_SIZE})"
        )
    reader.seek(0)
    header = reader.read(_NGP_HEADER_SIZE)
    if header[:4] != _NGP_SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid signature {header[:4]!r}, expected {_NGP_SIGNATURE!r}"
        )

    packed_size, width, height, bytes_per_pixel = struct.unpack_from(
        "<iIIH", header, _NGP_META_OFFSET
    )
    (unpacked_size,) = struct.unpack_from("<i", header, _NGP_UNPACKED_OFFSET)
    bpp = bytes_per_pixel * 8

    if packed_size <= 0:
        raise CorruptArchiveError(f"{fmt}: invalid packed size {packed_size}")
    if unpacked_size <= 0 or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(f"{fmt}: invalid unpacked size {unpacked_size}")

    validate_image_dimensions(width, height, fmt=fmt)

    if bpp not in _SUPPORTED_BPPS:
        raise CorruptArchiveError(f"{fmt}: unsupported color depth {bpp} bpp")

    expected_pixel_bytes = width * height * bytes_per_pixel
    if unpacked_size < expected_pixel_bytes:
        raise CorruptArchiveError(
            f"{fmt}: unpacked size {unpacked_size} smaller than required {expected_pixel_bytes}"
        )

    if reader.length >= 0 and _NGP_HEADER_SIZE + packed_size > reader.length:
        raise CorruptArchiveError(
            f"{fmt}: packed payload out of bounds "
            f"(offset={_NGP_HEADER_SIZE}, size={packed_size}, total={reader.length})"
        )

    return _NgpHeader(
        width=width,
        height=height,
        bpp=bpp,
        packed_size=packed_size,
        unpacked_size=unpacked_size,
    )


@register_image_decoder
class NagsNgpDecoder(NativeImageDecoder):
    """Decoder for NAGS engine NGP (zlib-compressed raw pixel) images."""

    tag: ClassVar[str] = "NGP"
    description: ClassVar[str] = "NAGS engine image format"
    extensions: ClassVar[tuple[str, ...]] = ("ngp",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the 'NGP ' signature and a full header."""
        if reader.length >= 0 and reader.length < _NGP_HEADER_SIZE:
            return False
        reader.seek(0)
        sig = reader.peek(4)
        return len(sig) == 4 and sig == _NGP_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read image dimensions and color depth metadata without decompressing pixels."""
        info = _parse_header(reader, self.tag)
        return ImageMeta(
            width=info.width,
            height=info.height,
            bpp=info.bpp,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decompress and convert NGP pixel data into a top-down DecodedImage."""
        info = _parse_header(reader, self.tag)
        reader.seek(_NGP_HEADER_SIZE)
        compressed = reader.read(info.packed_size)
        raw = safe_zlib_decompress(compressed, max_size=info.unpacked_size)
        if len(raw) != info.unpacked_size:
            raise CorruptArchiveError(
                f"{self.tag}: decompressed size {len(raw)} != header unpacked size {info.unpacked_size}"
            )

        channels = info.bpp // 8
        pixel_data = raw[: info.width * info.height * channels]

        if info.bpp == 32:
            pixels = bgra_to_rgba(pixel_data)
            mode = "RGBA"
        elif info.bpp == 24:
            pixels = bgr_to_rgb(pixel_data)
            mode = "RGB"
        else:  # 8 bpp
            pixels = pixel_data
            mode = "L"

        return DecodedImage(
            width=info.width,
            height=info.height,
            mode=mode,
            pixels=pixels,
        )
