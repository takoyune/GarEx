"""Pure-Python decoder for TanukiSoft AMAP (.af) 8-bit grayscale images.

Reference:
    https://github.com/morkt/GARbro/blob/master/ArcFormats/TanukiSoft/ImageAF.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_AMAP_SIGNATURE = b"AMAP"
_HEADER_SIZE = 0x14
_PAYLOAD_OFFSET = 0x14
_FRAME_SIZE = 0x1000
_FRAME_MASK = _FRAME_SIZE - 1
_FRAME_INIT_POS = 0xFEE


def _decompress_amap_lzss(data: bytes, unpacked_size: int) -> bytes:
    """Decompress TanukiSoft AMAP LZSS stream (inverted length nibble).

    Unlike standard Okumura 1989 LZSS, the 4-bit match length nibble in ``hi``
    is bitwise-inverted: ``count = 3 + (~hi & 0x0F)``.
    """
    if unpacked_size < 0 or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"AMAP: invalid unpacked_size {unpacked_size} "
            f"(limit {DEFAULT_MAX_DECOMPRESS_SIZE})"
        )

    frame = bytearray(_FRAME_SIZE)
    frame_pos = _FRAME_INIT_POS
    output = bytearray()
    in_pos = 0
    in_len = len(data)
    ctl = 0

    while len(output) < unpacked_size:
        ctl >>= 1
        if (ctl & 0x100) == 0:
            if in_pos >= in_len:
                break
            ctl = data[in_pos] | 0xFF00
            in_pos += 1
        if ctl & 1:
            if in_pos >= in_len:
                break
            b = data[in_pos]
            in_pos += 1
            frame[frame_pos] = b
            frame_pos = (frame_pos + 1) & _FRAME_MASK
            output.append(b)
        else:
            if in_pos + 1 >= in_len:
                break
            lo = data[in_pos]
            hi = data[in_pos + 1]
            in_pos += 2
            offset = ((hi & 0xF0) << 4) | lo
            count = 3 + (~hi & 0x0F)
            for _ in range(count):
                if len(output) >= unpacked_size:
                    break
                v = frame[offset]
                offset = (offset + 1) & _FRAME_MASK
                frame[frame_pos] = v
                frame_pos = (frame_pos + 1) & _FRAME_MASK
                output.append(v)

    return bytes(output)


@register_image_decoder
class TanukiSoftAmapDecoder(NativeImageDecoder):
    """Decoder for TanukiSoft LZSS-compressed 8-bit grayscale AMAP (.af) images."""

    tag: ClassVar[str] = "AMAP"
    description: ClassVar[str] = "TanukiSoft bitmap format"
    extensions: ClassVar[tuple[str, ...]] = ("af",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid AMAP signature."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HEADER_SIZE)
        return len(header) >= _HEADER_SIZE and header[:4] == _AMAP_SIGNATURE

    def _parse_header(self, reader: BinaryReader) -> tuple[ImageMeta, int]:
        """Parse and validate the AMAP header, returning (meta, unpacked_size)."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: stream too short ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        reader.seek(0)
        header = reader.read(_HEADER_SIZE)
        if header[:4] != _AMAP_SIGNATURE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid signature {header[:4]!r}, expected {_AMAP_SIGNATURE!r}"
            )
        width, height = struct.unpack_from("<HH", header, 4)
        validate_image_dimensions(width, height, fmt=self.tag)
        (unpacked_size,) = struct.unpack_from("<i", header, 0x10)
        expected_pixels = width * height
        if unpacked_size < expected_pixels or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid unpacked size {unpacked_size} "
                f"for {width}x{height} image (expected >= {expected_pixels})"
            )
        meta = ImageMeta(
            width=width,
            height=height,
            bpp=8,
            format=self.tag,
        )
        return meta, unpacked_size

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse AMAP header metadata and validate image dimensions."""
        meta, _ = self._parse_header(reader)
        return meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode LZSS-compressed AMAP pixels into top-down mode 'L'."""
        meta, unpacked_size = self._parse_header(reader)
        if reader.length >= 0 and reader.length <= _PAYLOAD_OFFSET:
            raise CorruptArchiveError(
                f"{self.tag}: missing compressed pixel payload at offset {_PAYLOAD_OFFSET}"
            )
        reader.seek(_PAYLOAD_OFFSET)
        compressed = reader.read(reader.length - _PAYLOAD_OFFSET)
        raw_pixels = _decompress_amap_lzss(compressed, unpacked_size)
        expected_pixels = meta.width * meta.height
        if len(raw_pixels) < expected_pixels:
            raise CorruptArchiveError(
                f"{self.tag}: truncated LZSS pixel data: got {len(raw_pixels)} bytes, "
                f"expected {expected_pixels}"
            )
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="L",
            pixels=raw_pixels[:expected_pixels],
        )
