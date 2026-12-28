"""Pure-Python decoder for Crowd CWD (uncompressed BGR555) images.

Reference:
- https://github.com/morkt/GARbro/blob/master/ArcFormats/Crowd/ImageCWL.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr555_to_rgb,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_SIGNATURE = b"cwd format  - version 1.00 -"
_HEADER_SIZE = 0x38
_WIDTH_OFFSET = 0x2C
_HEIGHT_OFFSET = 0x30
_KEY_OFFSET = 0x34
_KEY_BASE = 0x259A
_BPP = 15
_U32_MASK = 0xFFFFFFFF


def _read_header_meta(reader: BinaryReader, fmt: str) -> ImageMeta:
    """Validate the 0x38-byte CWD header and decode dimensions."""
    reader.seek(0)
    header = reader.read(_HEADER_SIZE)
    if len(header) < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: truncated header ({len(header)} bytes, expected {_HEADER_SIZE})"
        )
    if header[: len(_SIGNATURE)] != _SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid signature {header[: len(_SIGNATURE)]!r}, expected {_SIGNATURE!r}"
        )

    key = (header[_KEY_OFFSET] + _KEY_BASE) & _U32_MASK
    raw_width, raw_height = struct.unpack_from("<II", header, _WIDTH_OFFSET)
    width = (raw_width + key) & _U32_MASK
    height = (raw_height + key) & _U32_MASK

    validate_image_dimensions(width, height, fmt=fmt)
    return ImageMeta(width=width, height=height, bpp=_BPP, format=fmt)


@register_image_decoder
class CrowdCwdDecoder(NativeImageDecoder):
    """Decoder for Crowd CWD uncompressed 15-bit BGR555 bitmaps."""

    tag: ClassVar[str] = "CWD"
    description: ClassVar[str] = "Crowd hi-color bitmap"
    extensions: ClassVar[tuple[str, ...]] = (".cwd",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the 28-byte CWD signature."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HEADER_SIZE)
        return len(header) >= _HEADER_SIZE and header[: len(_SIGNATURE)] == _SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read CWD image dimensions and bit depth without decoding pixels."""
        return _read_header_meta(reader, self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode raw little-endian BGR555 pixels into a top-down RGB image."""
        meta = _read_header_meta(reader, self.tag)
        pixel_bytes = meta.width * meta.height * 2
        remaining = reader.remaining()
        if remaining >= 0 and remaining < pixel_bytes:
            raise CorruptArchiveError(
                f"{self.tag}: unexpected end of file ({remaining} bytes < {pixel_bytes})"
            )
        pixels = reader.read(pixel_bytes)
        if len(pixels) != pixel_bytes:
            raise CorruptArchiveError(
                f"{self.tag}: unexpected end of file ({len(pixels)} bytes < {pixel_bytes})"
            )
        rgb = bgr555_to_rgb(pixels)
        return DecodedImage(width=meta.width, height=meta.height, mode="RGB", pixels=rgb)
