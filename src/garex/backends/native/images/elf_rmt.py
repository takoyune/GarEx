"""Pure-Python decoder for elf Ai5 engine RMT images."""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import (
    DEFAULT_MAX_DECOMPRESS_SIZE,
    BinaryReader,
)
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgra_to_rgba,
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_RMT_SIGNATURE = b"RMT "
_RMT_HEADER_SIZE = 0x14
_RMT_CHANNELS = 4


def _parse_header(reader: BinaryReader, fmt: str) -> ImageMeta:
    """Read and validate the 20-byte RMT header."""
    reader.seek(0)
    header = reader.read(_RMT_HEADER_SIZE)
    if header[:4] != _RMT_SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid signature {header[:4]!r}, expected {_RMT_SIGNATURE!r}"
        )
    offset_x, offset_y, width, height = struct.unpack_from("<iiII", header, 4)
    validate_image_dimensions(width, height, fmt=fmt)
    return ImageMeta(
        width=width,
        height=height,
        bpp=32,
        format=fmt,
        offset_x=offset_x,
        offset_y=offset_y,
    )


def _reconstruct_deltas(buffer: bytearray, stride: int) -> None:
    """In-place inverse delta filter matching RmtFormat.Read (mod 256)."""
    for i in range(4, stride):
        buffer[i] = (buffer[i] + buffer[i - 4]) & 0xFF
    total = len(buffer)
    for i in range(stride, total):
        buffer[i] = (buffer[i] + buffer[i - stride]) & 0xFF


@register_image_decoder
class ElfRmtDecoder(NativeImageDecoder):
    """Decoder for elf Ai5 engine RMT (LZSS BGRA32) images."""

    tag: ClassVar[str] = "RMT"
    description: ClassVar[str] = "Ai5 engine compressed image format"
    extensions: ClassVar[tuple[str, ...]] = ("rmt",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the 'RMT ' signature."""
        if reader.length >= 0 and reader.length < _RMT_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_RMT_HEADER_SIZE)
        return len(header) >= _RMT_HEADER_SIZE and header[:4] == _RMT_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read RMT image metadata without decompressing pixels."""
        return _parse_header(reader, self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decompress, reconstruct deltas, flip vertically, and return RGBA32."""
        meta = _parse_header(reader, self.tag)
        stride = meta.width * _RMT_CHANNELS
        expected_size = stride * meta.height
        if expected_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: uncompressed pixel size {expected_size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        remaining = reader.remaining()
        if remaining == 0:
            raise CorruptArchiveError(f"{self.tag}: missing compressed pixel payload")
        compressed = reader.read(remaining) if remaining > 0 else reader._stream.read()

        raw = decompress_lzss(
            compressed,
            uncompressed_size=expected_size,
            max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
        )
        if len(raw) != expected_size:
            raise CorruptArchiveError(
                f"{self.tag}: truncated LZSS payload ({len(raw)} < {expected_size} bytes)"
            )

        pixels = bytearray(raw)
        _reconstruct_deltas(pixels, stride)
        top_down_bgra = flip_rows(bytes(pixels), meta.width, meta.height, _RMT_CHANNELS)
        rgba = bgra_to_rgba(top_down_bgra)

        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGBA",
            pixels=rgba,
            offset_x=meta.offset_x,
            offset_y=meta.offset_y,
        )
