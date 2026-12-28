"""Pure-Python decoder for Hypatia/Kogado LSG bitmap images.

Reference:
    https://github.com/morkt/GARbro/blob/master/ArcFormats/Hypatia/ImageLSG.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    MAX_IMAGE_PIXELS,
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    apply_palette_indexed,
    bgr_to_rgb,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_LSG_SIGNATURE = b"BM\x00\x00"  # uint32 LE 0x00004D42 ('BM')
_LSG_HEADER_SIZE = 0x14
_DEFAULT_PALETTE_NAME = "base.pal"
_PALETTE_ENTRIES = 0x100
_PALETTE_RGB_SIZE = _PALETTE_ENTRIES * 3


def _rgb_palette_to_bgra(palette_rgb: bytes) -> bytes:
    """Convert a 256-entry RGB palette (768 bytes) to BGRA32 (1024 bytes)."""
    bgra = bytearray(_PALETTE_ENTRIES * 4)
    for i in range(_PALETTE_ENTRIES):
        src = i * 3
        dst = i * 4
        bgra[dst] = palette_rgb[src + 2]
        bgra[dst + 1] = palette_rgb[src + 1]
        bgra[dst + 2] = palette_rgb[src]
        bgra[dst + 3] = 0xFF
    return bytes(bgra)


def _load_default_palette(reader: BinaryReader) -> bytes | None:
    """Load sibling <stem>.pal or base.pal RGB palette if available on disk."""
    path = reader.path
    if path is None:
        return None
    pal_path = path.with_suffix(".pal")
    if not pal_path.is_file():
        pal_path = path.parent / _DEFAULT_PALETTE_NAME
    if not pal_path.is_file():
        return None
    try:
        with open(pal_path, "rb") as fh:
            raw = fh.read(_PALETTE_RGB_SIZE)
    except OSError as exc:
        raise CorruptArchiveError(
            f"LSG: failed to read palette '{pal_path.name}': {exc}"
        ) from exc
    if len(raw) < _PALETTE_RGB_SIZE:
        raise CorruptArchiveError(
            f"LSG: truncated palette '{pal_path.name}': "
            f"expected {_PALETTE_RGB_SIZE} bytes, got {len(raw)}"
        )
    return _rgb_palette_to_bgra(raw)


@register_image_decoder
class HypatiaLsgDecoder(NativeImageDecoder):
    """Decoder for Hypatia/Kogado LSG uncompressed 8-bit/24-bit bitmap images."""

    tag: ClassVar[str] = "LSG"
    description: ClassVar[str] = "Kogado image format"
    extensions: ClassVar[tuple[str, ...]] = ("lsg",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid LSG header."""
        if reader.length >= 0 and reader.length < _LSG_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_LSG_HEADER_SIZE)
        if len(header) < _LSG_HEADER_SIZE or header[:4] != _LSG_SIGNATURE:
            return False
        bitmap_size, bpp, width, height = struct.unpack_from("<iiII", header, 4)
        if bpp not in (8, 24):
            return False
        if (
            width <= 0
            or height <= 0
            or width > MAX_IMAGE_DIM
            or height > MAX_IMAGE_DIM
            or width * height > MAX_IMAGE_PIXELS
        ):
            return False
        expected_size = width * height * (bpp // 8)
        if bitmap_size < expected_size:
            return False
        if reader.length >= 0 and bitmap_size > reader.length - _LSG_HEADER_SIZE:
            return False
        return True

    def _parse_header(self, reader: BinaryReader) -> tuple[ImageMeta, int]:
        """Parse and validate the 20-byte LSG header, returning (meta, bitmap_size)."""
        if reader.length >= 0 and reader.length < _LSG_HEADER_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: stream too short ({reader.length} < {_LSG_HEADER_SIZE} bytes)"
            )
        reader.seek(0)
        header = reader.read(_LSG_HEADER_SIZE)
        if header[:4] != _LSG_SIGNATURE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid signature {header[:4]!r}, expected {_LSG_SIGNATURE!r}"
            )
        bitmap_size, bpp, width, height = struct.unpack_from("<iiII", header, 4)
        if bpp not in (8, 24):
            raise CorruptArchiveError(
                f"{self.tag}: unsupported bit depth {bpp}, expected 8 or 24"
            )
        validate_image_dimensions(width, height, fmt=self.tag)
        expected_size = width * height * (bpp // 8)
        if bitmap_size < expected_size:
            raise CorruptArchiveError(
                f"{self.tag}: bitmap_size {bitmap_size} smaller than required {expected_size}"
            )
        meta = ImageMeta(
            width=width,
            height=height,
            bpp=bpp,
            format=self.tag,
        )
        return meta, bitmap_size

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse LSG header metadata and validate dimensions and bounds."""
        meta, _ = self._parse_header(reader)
        return meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode LSG pixel payload into mode 'L' (8-bit gray) or 'RGB' (paletted/24-bit)."""
        meta, bitmap_size = self._parse_header(reader)
        expected_size = meta.width * meta.height * (meta.bpp // 8)
        if reader.length >= 0 and reader.length - _LSG_HEADER_SIZE < bitmap_size:
            raise CorruptArchiveError(
                f"{self.tag}: truncated pixel data: need {bitmap_size} bytes, "
                f"have {max(0, reader.length - _LSG_HEADER_SIZE)}"
            )
        reader.seek(_LSG_HEADER_SIZE)
        raw_pixels = reader.read(bitmap_size)
        pixels = raw_pixels[:expected_size]

        if meta.bpp == 8:
            palette_bgra = _load_default_palette(reader)
            if palette_bgra is not None:
                rgb = apply_palette_indexed(
                    pixels,
                    palette_bgra,
                    width=meta.width,
                    height=meta.height,
                    has_alpha=False,
                )
                return DecodedImage(
                    width=meta.width,
                    height=meta.height,
                    mode="RGB",
                    pixels=rgb,
                )
            return DecodedImage(
                width=meta.width,
                height=meta.height,
                mode="L",
                pixels=pixels,
            )

        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGB",
            pixels=bgr_to_rgb(pixels),
        )
