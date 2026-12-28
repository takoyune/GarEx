"""Pure-Python decoder for CsWare B5 images."""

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

_SIGNATURE = b"b5w\x00"
_HEADER_SIZE = 8
_OFFSET_WIDTH = 4
_OFFSET_HEIGHT = 6
_BPP = 16


def _parse_b5_header(reader: BinaryReader, fmt: str) -> tuple[ImageMeta, bool]:
    """Read and validate the 8-byte B5 header."""
    reader.seek(0)
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
        )
    header = reader.read(_HEADER_SIZE)
    sig = header[:4]
    if sig != _SIGNATURE:
        raise CorruptArchiveError(f"{fmt}: invalid signature {sig!r}")
    width = int.from_bytes(header[_OFFSET_WIDTH : _OFFSET_WIDTH + 2], "little")
    height = int.from_bytes(header[_OFFSET_HEIGHT : _OFFSET_HEIGHT + 2], "little")
    validate_image_dimensions(width, height, fmt=fmt)
    swap_rgb = header[2] != ord("w")
    meta = ImageMeta(width=width, height=height, bpp=_BPP, format=fmt)
    return meta, swap_rgb


def _build_offsets_table(width: int) -> tuple[int, ...]:
    """Build the 128-entry B5 relative pixel offset table."""
    offsets: list[int] = [x for x in range(-1, -9, -1)]
    row_offset = -width
    for _ in range(8):
        for x in range(6, -9, -1):
            offsets.append(row_offset + x)
        row_offset -= width
    return tuple(offsets)


def _unpack_b5(
    reader: BinaryReader,
    width: int,
    height: int,
    *,
    swap_rgb: bool,
    fmt: str,
) -> bytes:
    """Unpack the B5 16-bit token stream into little-endian BGR555 bytes."""
    offsets = _build_offsets_table(width)
    total_pixels = width * height
    pixels = bytearray(total_pixels * 2)
    reader.seek(_HEADER_SIZE)

    dst_row = 0
    for y in range(height):
        dst = dst_row
        remaining = width
        while remaining > 0:
            v = reader.read_u16_le()
            if v & 0x8000:
                if swap_rgb:
                    v = (
                        ((v | 0xFFE0) << 10)
                        | ((v >> 10) & 0x1F)
                        | (v & 0x3E0)
                    ) & 0xFFFF
                else:
                    v &= 0x7FFF
                struct.pack_into("<H", pixels, dst * 2, v)
                dst += 1
                remaining -= 1
            else:
                count = v & 0xFF
                if count == 0:
                    raise CorruptArchiveError(
                        f"{fmt}: zero-length copy token at row {y}"
                    )
                if count > remaining:
                    raise CorruptArchiveError(
                        f"{fmt}: copy count {count} exceeds remaining row width "
                        f"{remaining} at row {y}"
                    )
                src_delta = offsets[v >> 8]
                for _ in range(count):
                    src = dst + src_delta
                    if src < 0 or src >= dst:
                        raise CorruptArchiveError(
                            f"{fmt}: invalid backreference offset {src_delta} "
                            f"at pixel {dst} (row {y})"
                        )
                    src_byte = src * 2
                    dst_byte = dst * 2
                    pixels[dst_byte] = pixels[src_byte]
                    pixels[dst_byte + 1] = pixels[src_byte + 1]
                    dst += 1
                remaining -= count
        dst_row += width

    return bytes(pixels)


@register_image_decoder
class CsWareB5ImageDecoder(NativeImageDecoder):
    """Decoder for CsWare 16-bit BGR555 B5 images."""

    tag: ClassVar[str] = "B5"
    description: ClassVar[str] = "CsWare image format"
    extensions: ClassVar[tuple[str, ...]] = ("b5",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid B5 header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            _parse_b5_header(reader, self.tag)
        except CorruptArchiveError:
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate B5 image metadata."""
        meta, _ = _parse_b5_header(reader, self.tag)
        return meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode compressed top-down BGR555 B5 pixels into top-down RGB24."""
        meta, swap_rgb = _parse_b5_header(reader, self.tag)
        raw_bgr555 = _unpack_b5(
            reader,
            meta.width,
            meta.height,
            swap_rgb=swap_rgb,
            fmt=self.tag,
        )
        rgb = bgr555_to_rgb(raw_bgr555)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGB",
            pixels=rgb,
        )
