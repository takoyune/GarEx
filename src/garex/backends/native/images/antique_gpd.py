"""Pure-Python native decoder for An*tique GPD images (`GPD/ANTIQUE`).

Reference:
- https://github.com/morkt/GARbro/blob/master/ArcFormats/Antique/ImageGPD.cs
"""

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
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_SIGNATURE = b"GPD "  # 0x20445047 little-endian
_HEADER_SIZE = 0x18
_SUPPORTED_BPP = (8, 24, 32)
_MAX_PALETTE_COLORS = 256


@register_image_decoder
class AntiqueGpdDecoder(NativeImageDecoder):
    """Decoder for bottom-up 8/24/32-bpp An*tique GPD images."""

    tag: ClassVar[str] = "GPD/ANTIQUE"
    description: ClassVar[str] = "An*tique image format"
    extensions: ClassVar[tuple[str, ...]] = ("gpd",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def _parse_header(self, reader: BinaryReader) -> tuple[ImageMeta, int]:
        reader.seek(0)
        header = reader.read(_HEADER_SIZE)
        if header[:4] != _SIGNATURE:
            raise CorruptArchiveError("GPD/ANTIQUE: invalid signature")
        width, height, colors, bpp = struct.unpack_from("<IIii", header, 8)
        validate_image_dimensions(width, height, fmt=self.tag)
        if bpp not in _SUPPORTED_BPP:
            raise CorruptArchiveError(f"GPD/ANTIQUE: unsupported bpp {bpp}")
        if bpp == 8 and (colors <= 0 or colors > _MAX_PALETTE_COLORS):
            raise CorruptArchiveError(
                f"GPD/ANTIQUE: invalid palette color count {colors}"
            )
        meta = ImageMeta(
            width=width,
            height=height,
            bpp=bpp,
            format=self.tag,
        )
        return meta, colors

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream starts with a valid GPD/ANTIQUE header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HEADER_SIZE)
        if len(header) < _HEADER_SIZE or header[:4] != _SIGNATURE:
            return False
        width, height, colors, bpp = struct.unpack_from("<IIii", header, 8)
        if width == 0 or height == 0 or bpp not in _SUPPORTED_BPP:
            return False
        if bpp == 8 and (colors <= 0 or colors > _MAX_PALETTE_COLORS):
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read GPD/ANTIQUE header metadata and validate dimensions."""
        meta, _ = self._parse_header(reader)
        return meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode a raw or LZSS-compressed bottom-up An*tique GPD image."""
        meta, colors = self._parse_header(reader)
        reader.seek(_HEADER_SIZE)

        palette_bgra: bytes | None = None
        if meta.bpp == 8:
            palette_bgra = reader.read(colors * 4)

        stride = meta.width * (meta.bpp // 8)
        unpacked_size = stride * meta.height
        packed_size = reader.read_i32_le()

        if packed_size == -1:
            raw_pixels = reader.read(unpacked_size)
        elif packed_size < -1:
            raise CorruptArchiveError(
                f"GPD/ANTIQUE: invalid packed size {packed_size}"
            )
        else:
            remaining = reader.remaining()
            if remaining >= 0 and packed_size > remaining:
                raise CorruptArchiveError(
                    f"GPD/ANTIQUE: packed size {packed_size} exceeds remaining bytes {remaining}"
                )
            if packed_size > 0:
                compressed = reader.read(packed_size)
            elif remaining > 0:
                compressed = reader.read(remaining)
            else:
                compressed = b""
            if not compressed:
                raise CorruptArchiveError("GPD/ANTIQUE: empty compressed pixel stream")
            raw_pixels = decompress_lzss(compressed, unpacked_size)
            if len(raw_pixels) < unpacked_size:
                raise CorruptArchiveError(
                    f"GPD/ANTIQUE: truncated decompressed pixel data ({len(raw_pixels)} < {unpacked_size})"
                )

        if meta.bpp == 8:
            assert palette_bgra is not None
            rgb_bottom_up = apply_palette_indexed(
                raw_pixels,
                palette_bgra,
                width=meta.width,
                height=meta.height,
                stride=stride,
                has_alpha=False,
            )
            pixels = flip_rows(rgb_bottom_up, meta.width, meta.height, 3)
            mode = "RGB"
        elif meta.bpp == 24:
            rgb_bottom_up = bgr_to_rgb(raw_pixels)
            pixels = flip_rows(rgb_bottom_up, meta.width, meta.height, 3)
            mode = "RGB"
        else:
            rgba_bottom_up = bgra_to_rgba(raw_pixels, force_opaque=True)
            pixels = flip_rows(rgba_bottom_up, meta.width, meta.height, 4)
            mode = "RGBA"

        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode=mode,
            pixels=pixels,
            offset_x=meta.offset_x,
            offset_y=meta.offset_y,
        )
