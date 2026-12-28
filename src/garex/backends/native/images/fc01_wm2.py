"""Pure-Python decoder for FC01 (F&C Co.) WM2 bitmap mask images."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_SIGNATURE = b"2.0\x00"
_HEADER_SIZE = 12
_ROW_ENTRY_SIZE = 16


@dataclass(frozen=True)
class _Wm2Header:
    width: int
    height: int


@register_image_decoder
class Fc01Wm2ImageDecoder(NativeImageDecoder):
    """Decoder for F&C Co. (FC01) WM2 8-bit grayscale bitmap mask images."""

    tag: ClassVar[str] = "WM2"
    description: ClassVar[str] = "F&C Co. bitmap mask"
    extensions: ClassVar[tuple[str, ...]] = ("wm2",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid WM2 header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            header = reader.read(_HEADER_SIZE)
        except CorruptArchiveError:
            return False
        if header[:4] != _SIGNATURE:
            return False
        width, height = struct.unpack_from("<II", header, 4)
        try:
            validate_image_dimensions(width, height, fmt=self.tag)
        except CorruptArchiveError:
            return False
        return True

    def _parse_header(self, reader: BinaryReader) -> _Wm2Header:
        reader.seek(0)
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"WM2: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        header = reader.read(_HEADER_SIZE)
        if header[:4] != _SIGNATURE:
            raise CorruptArchiveError(f"WM2: invalid signature {header[:4]!r}")
        width, height = struct.unpack_from("<II", header, 4)
        validate_image_dimensions(width, height, fmt=self.tag)
        return _Wm2Header(width=width, height=height)

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 12-byte WM2 header."""
        hdr = self._parse_header(reader)
        return ImageMeta(
            width=hdr.width,
            height=hdr.height,
            bpp=8,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode a WM2 sparse-row grayscale mask into a top-down DecodedImage."""
        hdr = self._parse_header(reader)
        width = hdr.width
        height = hdr.height
        table_size = height * _ROW_ENTRY_SIZE
        data_pos = _HEADER_SIZE + table_size

        if reader.length >= 0 and reader.length < data_pos:
            raise CorruptArchiveError(
                f"WM2: truncated row table ({reader.length} < {data_pos} bytes)"
            )

        reader.seek(_HEADER_SIZE)
        table_bytes = reader.read(table_size)
        if len(table_bytes) < table_size:
            raise CorruptArchiveError(
                f"WM2: truncated row table ({len(table_bytes)} < {table_size} bytes)"
            )

        output = bytearray(width * height)
        for y, (flag, x_offset, length, rel_offset) in enumerate(
            struct.iter_unpack("<iiii", table_bytes)
        ):
            if flag == 0:
                continue
            if x_offset < 0 or length < 0 or x_offset + length > width:
                raise CorruptArchiveError(
                    f"WM2: row {y} span out of bounds "
                    f"(x_offset={x_offset}, length={length}, width={width})"
                )
            if rel_offset < 0:
                raise CorruptArchiveError(
                    f"WM2: row {y} negative data offset ({rel_offset})"
                )
            abs_pos = data_pos + rel_offset
            if reader.length >= 0 and abs_pos + length > reader.length:
                raise CorruptArchiveError(
                    f"WM2: row {y} data out of bounds "
                    f"(offset={abs_pos}, length={length}, stream_length={reader.length})"
                )
            if length == 0:
                continue
            reader.seek(abs_pos)
            chunk = reader.read(length)
            if len(chunk) < length:
                raise CorruptArchiveError(
                    f"WM2: row {y} truncated pixel data ({len(chunk)} < {length} bytes)"
                )
            dst = y * width + x_offset
            output[dst : dst + length] = chunk

        return DecodedImage(
            width=width,
            height=height,
            mode="L",
            pixels=bytes(output),
        )
