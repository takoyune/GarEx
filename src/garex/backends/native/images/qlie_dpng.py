"""DPNG (QLIE tiled PNG) image decoder (Pure Python, stdlib only).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Qlie/ImageDPNG.cs
- Specification: docs/formats/IMG_DPNG.md
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.images.psm import PSM_SIGNATURE, PsmImageDecoder
from garex.errors import CorruptArchiveError

DPNG_SIGNATURE = b"DPNG"  # 0x474E5044 little-endian
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_HEADER_SIZE = 0x14  # 20 bytes
_TILE_HEADER_SIZE = 0x1C  # 28 bytes (x, y, w, h, size, 8 reserved)


def _read_dpng_header(reader: BinaryReader) -> tuple[int, int, int]:
    """Validate and parse the 20-byte DPNG header.

    Returns (tile_count, width, height).
    """
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"DPNG: stream too short for header ({reader.length} bytes)"
        )
    reader.seek(0)
    header = reader.read_exact(_HEADER_SIZE)
    if header[:4] != DPNG_SIGNATURE:
        raise CorruptArchiveError(f"DPNG: invalid signature {header[:4]!r}")

    tile_count, width, height = struct.unpack_from("<iII", header, 8)
    if tile_count <= 0:
        raise CorruptArchiveError(f"DPNG: invalid tile count {tile_count}")
    if reader.length >= 0:
        min_bytes = _HEADER_SIZE + tile_count * _TILE_HEADER_SIZE
        if min_bytes > reader.length:
            raise CorruptArchiveError(
                f"DPNG: tile count {tile_count} requires at least {min_bytes} bytes "
                f"(stream length {reader.length})"
            )
    validate_image_dimensions(width, height, fmt="DPNG")
    return tile_count, width, height


def _to_rgba_bytes(tile: DecodedImage) -> bytes:
    """Convert a decoded tile image (RGBA, RGB, or L) to RGBA bytes."""
    if tile.mode == "RGBA":
        return tile.pixels
    count = tile.width * tile.height
    out = bytearray(count * 4)
    if tile.mode == "RGB":
        src = tile.pixels
        out[0::4] = src[0::3]
        out[1::4] = src[1::3]
        out[2::4] = src[2::3]
        out[3::4] = b"\xff" * count
        return bytes(out)
    if tile.mode == "L":
        src = tile.pixels
        out[0::4] = src
        out[1::4] = src
        out[2::4] = src
        out[3::4] = b"\xff" * count
        return bytes(out)
    raise CorruptArchiveError(f"DPNG: unsupported decoded tile mode {tile.mode!r}")


@register_image_decoder
class QlieDpngDecoder(NativeImageDecoder):
    """Decoder for QLIE DPNG tiled PNG container images."""

    tag: ClassVar[str] = "DPNG"
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = "QLIE tiled image format"
    extensions: ClassVar[tuple[str, ...]] = ("png",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HEADER_SIZE)
        if len(header) < _HEADER_SIZE or header[:4] != DPNG_SIGNATURE:
            return False
        tile_count = struct.unpack_from("<i", header, 8)[0]
        return tile_count > 0

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        _tile_count, width, height = _read_dpng_header(reader)
        return ImageMeta(width=width, height=height, bpp=32, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        tile_count, width, height = _read_dpng_header(reader)
        canvas = bytearray(width * height * 4)
        png_decoder = PsmImageDecoder()
        next_tile = _HEADER_SIZE

        for idx in range(tile_count):
            if reader.length >= 0 and next_tile + _TILE_HEADER_SIZE > reader.length:
                raise CorruptArchiveError(
                    f"DPNG: tile {idx} header at 0x{next_tile:X} exceeds stream length {reader.length}"
                )
            reader.seek(next_tile)
            tile_header = reader.read_exact(_TILE_HEADER_SIZE)
            x, y, _tw, _th, size = struct.unpack_from("<iiiiI", tile_header, 0)
            data_offset = next_tile + _TILE_HEADER_SIZE
            next_tile = data_offset + size

            if size == 0:
                continue
            if reader.length >= 0 and next_tile > reader.length:
                raise CorruptArchiveError(
                    f"DPNG: tile {idx} payload ({size} bytes at 0x{data_offset:X}) "
                    f"exceeds stream length {reader.length}"
                )

            png_bytes = reader.read_exact(size)
            if len(png_bytes) < 8 or png_bytes[:8] != _PNG_SIGNATURE:
                raise CorruptArchiveError(
                    f"DPNG: tile {idx} has invalid PNG signature"
                )

            tile_reader = BinaryReader(
                PSM_SIGNATURE + png_bytes[8:],
                name=f"{reader.name}#tile{idx}",
            )
            tile = png_decoder.decode(tile_reader)

            if x < 0 or y < 0 or x + tile.width > width or y + tile.height > height:
                raise CorruptArchiveError(
                    f"DPNG: tile {idx} rect ({x},{y},{tile.width}x{tile.height}) "
                    f"out of bounds for canvas {width}x{height}"
                )

            tile_rgba = _to_rgba_bytes(tile)
            tile_stride = tile.width * 4
            for row in range(tile.height):
                dst = ((y + row) * width + x) * 4
                src = row * tile_stride
                canvas[dst : dst + tile_stride] = tile_rgba[src : src + tile_stride]

        return DecodedImage(width=width, height=height, mode="RGBA", pixels=bytes(canvas))
