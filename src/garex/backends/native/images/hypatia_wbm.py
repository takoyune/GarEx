"""Pure-Python decoder for Hypatia WBM bitmap images."""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    apply_palette_indexed,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_WBM_SIGNATURE = b"!WBM"
_WBM_HEADER_SIZE = 12
_PALETTE_FILENAME = "data.act"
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


def _load_sidecar_palette(reader: BinaryReader) -> bytes | None:
    """Load sibling data.act RGB palette if decoding from disk and it exists."""
    path = reader.path
    if path is None:
        return None
    pal_path = path.parent / _PALETTE_FILENAME
    if not pal_path.is_file():
        return None
    try:
        with open(pal_path, "rb") as fh:
            raw = fh.read(_PALETTE_RGB_SIZE)
    except OSError as exc:
        raise CorruptArchiveError(
            f"WBM/HYPATIA: failed to read palette '{pal_path.name}': {exc}"
        ) from exc
    if len(raw) < _PALETTE_RGB_SIZE:
        raise CorruptArchiveError(
            f"WBM/HYPATIA: truncated palette '{pal_path.name}': "
            f"expected {_PALETTE_RGB_SIZE} bytes, got {len(raw)}"
        )
    return _rgb_palette_to_bgra(raw)


@register_image_decoder
class HypatiaWbmDecoder(NativeImageDecoder):
    """Decoder for Hypatia WBM uncompressed 8-bit grayscale/indexed images."""

    tag: ClassVar[str] = "WBM/HYPATIA"
    description: ClassVar[str] = "Hypatia bitmap format"
    extensions: ClassVar[tuple[str, ...]] = ("wbm",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid !WBM header signature."""
        if reader.length >= 0 and reader.length < _WBM_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_WBM_HEADER_SIZE)
        return len(header) >= _WBM_HEADER_SIZE and header[:4] == _WBM_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse WBM header metadata and validate image dimensions."""
        reader.seek(0)
        header = reader.read(_WBM_HEADER_SIZE)
        if header[:4] != _WBM_SIGNATURE:
            raise CorruptArchiveError(
                f"WBM/HYPATIA: invalid signature {header[:4]!r}, expected {_WBM_SIGNATURE!r}"
            )
        width, height = struct.unpack_from("<HH", header, 4)
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=8,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode WBM pixel payload into grayscale (L) or paletted RGB."""
        meta = self.read_meta(reader)
        pixel_count = meta.width * meta.height
        if reader.length >= 0 and reader.length - _WBM_HEADER_SIZE < pixel_count:
            raise CorruptArchiveError(
                f"WBM/HYPATIA: truncated pixel data: need {pixel_count} bytes, "
                f"have {max(0, reader.length - _WBM_HEADER_SIZE)}"
            )
        reader.seek(_WBM_HEADER_SIZE)
        indices = reader.read(pixel_count)

        palette_bgra = _load_sidecar_palette(reader)
        if palette_bgra is not None:
            rgb = apply_palette_indexed(
                indices,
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
            pixels=indices,
        )
