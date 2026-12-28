"""Pure-Python decoder for ShiinaRio/Forest CHD 8-bit grayscale images.

Reference:
    https://github.com/morkt/GARbro/blob/master/ArcFormats/ShiinaRio/ImageCHD.cs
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
from garex.errors import CorruptArchiveError

_CHD_SIGNATURE = b"CHD\x00"
_HEADER_SIZE = 0x0C
_FRAME_HEADER_SIZE = 0x10
_MAX_ENTRY_COUNT = 0xFFFFF


@register_image_decoder
class ShiinaRioChdDecoder(NativeImageDecoder):
    """Decoder for Forest/ShiinaRio CHD grayscale images."""

    tag: ClassVar[str] = "CHD"
    description: ClassVar[str] = "Forest image format"
    extensions: ClassVar[tuple[str, ...]] = ("chd",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid CHD header and frame offset."""
        try:
            self._parse_header(reader)
        except CorruptArchiveError:
            return False
        return True

    def _parse_header(self, reader: BinaryReader) -> tuple[ImageMeta, int]:
        """Parse and validate the CHD header, returning (meta, row_table_offset)."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: stream too short ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        reader.seek(0)
        sig = reader.read(4)
        if sig != _CHD_SIGNATURE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid signature {sig!r}, expected {_CHD_SIGNATURE!r}"
            )
        count = reader.read_i32_le()
        if count < 0 or count > _MAX_ENTRY_COUNT:
            raise CorruptArchiveError(
                f"{self.tag}: entry count {count} out of range (0..{_MAX_ENTRY_COUNT})"
            )
        reader.read_i32_le()  # reserved/skipped field

        first_offset = 0
        for i in range(count):
            if reader.length >= 0 and _HEADER_SIZE + (i + 1) * 4 > reader.length:
                raise CorruptArchiveError(
                    f"{self.tag}: truncated offset table at entry {i}/{count}"
                )
            first_offset = reader.read_u32_le()
            if first_offset != 0:
                break

        if first_offset == 0:
            raise CorruptArchiveError(f"{self.tag}: no non-zero image offset found")

        if reader.length >= 0 and first_offset + _FRAME_HEADER_SIZE > reader.length:
            raise CorruptArchiveError(
                f"{self.tag}: frame header at 0x{first_offset:X} out of bounds "
                f"(file size {reader.length})"
            )

        reader.seek(first_offset)
        frame_header = reader.read(_FRAME_HEADER_SIZE)
        width, height, offset_x, offset_y = struct.unpack("<IIii", frame_header)
        validate_image_dimensions(width, height, fmt=self.tag)

        meta = ImageMeta(
            width=width,
            height=height,
            bpp=8,
            format=self.tag,
            offset_x=offset_x,
            offset_y=offset_y,
        )
        return meta, first_offset + _FRAME_HEADER_SIZE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read CHD image metadata without decoding scanlines."""
        meta, _ = self._parse_header(reader)
        return meta

    def _unpack(self, reader: BinaryReader, width: int, height: int, origin: int) -> bytes:
        """Unpack scanline-compressed 8-bit grayscale pixels."""
        table_size = height * 4
        if reader.length >= 0 and origin + table_size > reader.length:
            raise CorruptArchiveError(
                f"{self.tag}: row offset table at 0x{origin:X} ({table_size} bytes) out of bounds"
            )
        reader.seek(origin)
        raw_table = reader.read(table_size)
        rows = struct.unpack(f"<{height}I", raw_table)

        output = bytearray(width * height)
        for y in range(height):
            row_off = rows[y]
            if reader.length >= 0 and row_off >= reader.length:
                raise CorruptArchiveError(
                    f"{self.tag}: row {y} offset 0x{row_off:X} out of bounds "
                    f"(file size {reader.length})"
                )
            reader.seek(row_off)
            dst = y * width
            w = width
            while w > 0:
                skip = reader.read_u8()
                if skip == 0xFF:
                    skip = reader.read_u16_le()
                x = w - skip
                if x < 0:
                    raise CorruptArchiveError(
                        f"{self.tag}: row {y} skip count {skip} exceeds remaining width {w}"
                    )
                if x == 0:
                    break

                lit = reader.read_u8()
                if lit == 0:
                    lit = reader.read_u16_le()
                if skip == 0 and lit == 0:
                    raise CorruptArchiveError(
                        f"{self.tag}: row {y} encountered zero-length skip and literal run"
                    )
                if lit > x:
                    raise CorruptArchiveError(
                        f"{self.tag}: row {y} literal count {lit} exceeds remaining width {x}"
                    )
                if lit > 0:
                    chunk = reader.read(lit)
                    for i, value in enumerate(chunk):
                        output[dst + i] = (value + 0x57) & 0xFF
                    dst += lit
                w = x - lit

        return bytes(output)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode a CHD image into a top-down mode 'L' DecodedImage."""
        meta, origin = self._parse_header(reader)
        pixels = self._unpack(reader, meta.width, meta.height, origin)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="L",
            pixels=pixels,
            offset_x=meta.offset_x,
            offset_y=meta.offset_y,
        )
