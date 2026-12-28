"""Pure-Python decoder for Foster / BeF C25 32-bit BGRA bitmap images."""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_C25_SIGNATURE = b"C25\x00"
_C25_HEADER_SIZE = 12
_C25_FRAME_HEADER_SIZE = 16


@register_image_decoder
class FosterC25Decoder(NativeImageDecoder):
    """Decoder for Foster / BeF C25 row-indexed RLE 32-bit BGRA images."""

    tag: ClassVar[str] = "C25"
    description: ClassVar[str] = "BeF game engine image format"
    extensions: ClassVar[tuple[str, ...]] = ("c25",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid C25 header signature."""
        if reader.length >= 0 and reader.length < _C25_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_C25_HEADER_SIZE)
        if len(header) < _C25_HEADER_SIZE or header[:4] != _C25_SIGNATURE:
            return False
        count = struct.unpack_from("<i", header, 4)[0]
        return count > 0

    def _read_header_and_meta(self, reader: BinaryReader) -> tuple[ImageMeta, int]:
        reader.seek(0)
        header = reader.read(_C25_HEADER_SIZE)
        if header[:4] != _C25_SIGNATURE:
            raise CorruptArchiveError(
                f"C25: invalid signature {header[:4]!r}, expected {_C25_SIGNATURE!r}"
            )
        count, frame_offset = struct.unpack_from("<iI", header, 4)
        if count <= 0:
            raise CorruptArchiveError(f"C25: invalid frame count {count}")
        if frame_offset < _C25_HEADER_SIZE:
            raise CorruptArchiveError(
                f"C25: frame offset {frame_offset} overlaps file header"
            )
        if reader.length >= 0 and frame_offset + _C25_FRAME_HEADER_SIZE > reader.length:
            raise CorruptArchiveError(
                f"C25: frame header at {frame_offset} out of bounds "
                f"(file size {reader.length})"
            )

        reader.seek(frame_offset)
        width, height, offset_x, offset_y = struct.unpack(
            "<IIii", reader.read(_C25_FRAME_HEADER_SIZE)
        )
        validate_image_dimensions(width, height, fmt=self.tag)
        data_offset = frame_offset + _C25_FRAME_HEADER_SIZE
        meta = ImageMeta(
            width=width,
            height=height,
            bpp=32,
            format=self.tag,
            offset_x=offset_x,
            offset_y=offset_y,
        )
        return meta, data_offset

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse C25 header metadata and validate image dimensions."""
        meta, _ = self._read_header_and_meta(reader)
        return meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode C25 row-indexed BGRA stream into a top-down RGBA DecodedImage."""
        meta, data_offset = self._read_header_and_meta(reader)
        width = meta.width
        height = meta.height
        row_table_size = height * 4
        if reader.length >= 0 and data_offset + row_table_size > reader.length:
            raise CorruptArchiveError(
                f"C25: row offset table overflows stream "
                f"({data_offset + row_table_size} > {reader.length})"
            )

        reader.seek(data_offset)
        rows = struct.unpack(f"<{height}I", reader.read(row_table_size))

        output = bytearray(width * height * 4)
        for y, row_offset in enumerate(rows):
            if reader.length >= 0 and row_offset >= reader.length:
                raise CorruptArchiveError(
                    f"C25: row {y} offset {row_offset} out of bounds "
                    f"(file size {reader.length})"
                )
            reader.seek(row_offset)
            dst = y * width * 4
            x = 0
            while x < width:
                count = reader.read_u8()
                if count > 0x7F:
                    bpp = 3
                    count -= 0x80
                    if count >= 0x70:
                        bpp = 4
                        count -= 0x70
                    if count == 0:
                        count = reader.read_u16()
                    if count == 0 or x + count > width:
                        raise CorruptArchiveError(
                            f"C25: invalid literal run count {count} at row {y}, x={x} "
                            f"(width={width})"
                        )
                    if bpp == 4:
                        run_bytes = count * 4
                        output[dst : dst + run_bytes] = reader.read(run_bytes)
                        dst += run_bytes
                    else:
                        chunk = reader.read(count * 3)
                        src = 0
                        for _ in range(count):
                            output[dst] = chunk[src]
                            output[dst + 1] = chunk[src + 1]
                            output[dst + 2] = chunk[src + 2]
                            output[dst + 3] = 0xFF
                            src += 3
                            dst += 4
                else:
                    if count == 0:
                        count = reader.read_u16()
                    if count == 0 or x + count > width:
                        raise CorruptArchiveError(
                            f"C25: invalid skip run count {count} at row {y}, x={x} "
                            f"(width={width})"
                        )
                    dst += count * 4
                x += count

        rgba = bgra_to_rgba(bytes(output))
        return DecodedImage(
            width=width,
            height=height,
            mode="RGBA",
            pixels=rgba,
            offset_x=meta.offset_x,
            offset_y=meta.offset_y,
        )
