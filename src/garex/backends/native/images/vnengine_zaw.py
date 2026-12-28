"""Pure-Python decoder for GEM/VnEngine ZAW images."""

from __future__ import annotations

import struct
import zlib
from typing import ClassVar

from garex.backends.native.binary import BinaryReader, safe_zlib_decompress
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_ZAW_SIGNATURE = b"ZAW\x00"  # 0x0057415A little-endian
_ZAW_HEADER_SIZE = 0x40


def _header_crc32(header: bytes) -> int:
    """Compute IEEE CRC-32 over a 0x40-byte header with bytes 0x04..0x07 zeroed."""
    buf = bytearray(header)
    buf[4:8] = b"\x00\x00\x00\x00"
    return zlib.crc32(buf) & 0xFFFFFFFF


def _bpp_from_format_code(code: int) -> int:
    if code == 3:
        return 32
    if code == 2:
        return 16
    if code == 1:
        return 24
    return 8


def _scale_alpha(raw_alpha: int) -> int:
    return min((raw_alpha * 0xFF) // 0x80, 0xFF)


def _decode_gray_alpha(raw: bytes) -> bytes:
    """Expand 16-bpp (gray, alpha) pairs to RGBA32 with scaled alpha."""
    out = bytearray(len(raw) * 2)
    dst = 0
    for src in range(0, len(raw), 2):
        gray = raw[src]
        alpha = _scale_alpha(raw[src + 1])
        out[dst] = gray
        out[dst + 1] = gray
        out[dst + 2] = gray
        out[dst + 3] = alpha
        dst += 4
    return bytes(out)


def _scale_rgba_alpha(raw: bytes) -> bytes:
    """Copy RGBA32 pixels while rescaling alpha from 0x00..0x80 to 0x00..0xFF."""
    out = bytearray(raw)
    for idx in range(3, len(out), 4):
        out[idx] = _scale_alpha(out[idx])
    return bytes(out)


@register_image_decoder
class VnEngineZawDecoder(NativeImageDecoder):
    """Decoder for GEM/VnEngine ZAW zlib-compressed images."""

    tag: ClassVar[str] = "ZAW"
    description: ClassVar[str] = "GEM/vnengine image format"
    extensions: ClassVar[tuple[str, ...]] = ("zaw",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid ZAW signature and CRC-32."""
        if reader.length >= 0 and reader.length < _ZAW_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_ZAW_HEADER_SIZE)
        if len(header) < _ZAW_HEADER_SIZE or header[:4] != _ZAW_SIGNATURE:
            return False
        stored_crc = struct.unpack_from("<I", header, 4)[0]
        return stored_crc == _header_crc32(header)

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Validate the 0x40-byte ZAW header and return image metadata."""
        reader.seek(0)
        header = reader.read(_ZAW_HEADER_SIZE)
        if header[:4] != _ZAW_SIGNATURE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid signature {header[:4]!r}, expected {_ZAW_SIGNATURE!r}"
            )
        stored_crc = struct.unpack_from("<I", header, 4)[0]
        computed_crc = _header_crc32(header)
        if stored_crc != computed_crc:
            raise CorruptArchiveError(
                f"{self.tag}: header CRC-32 mismatch "
                f"(stored=0x{stored_crc:08X}, computed=0x{computed_crc:08X})"
            )
        bpp = _bpp_from_format_code(header[12])
        width, height, offset_x, offset_y = struct.unpack_from("<IIii", header, 0x10)
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=bpp,
            format=self.tag,
            offset_x=offset_x,
            offset_y=offset_y,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Validate the header, zlib-decompress pixel data, and return a DecodedImage."""
        meta = self.read_meta(reader)
        pixel_size = meta.bpp // 8
        expected_size = meta.width * meta.height * pixel_size

        reader.seek(_ZAW_HEADER_SIZE)
        remaining = reader.remaining()
        if remaining == 0:
            raise CorruptArchiveError(f"{self.tag}: missing compressed pixel payload")
        compressed = reader.read(remaining) if remaining > 0 else reader._stream.read()
        raw = safe_zlib_decompress(compressed, max_size=expected_size)
        if len(raw) != expected_size:
            raise CorruptArchiveError(
                f"{self.tag}: decompressed pixel size {len(raw)} != expected {expected_size}"
            )

        if meta.bpp == 24:
            mode = "RGB"
            pixels = raw
        elif meta.bpp == 8:
            mode = "L"
            pixels = raw
        elif meta.bpp == 16:
            mode = "RGBA"
            pixels = _decode_gray_alpha(raw)
        else:  # 32 bpp
            mode = "RGBA"
            pixels = _scale_rgba_alpha(raw)

        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode=mode,
            pixels=pixels,
            offset_x=meta.offset_x,
            offset_y=meta.offset_y,
        )
