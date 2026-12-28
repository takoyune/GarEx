"""Pure-Python decoder for M no Violet GRA/MAS images.

Reference:
    https://github.com/morkt/GARbro/blob/master/ArcFormats/MnoViolet/ImageGRA.cs
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr_to_rgb,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_SIG_GRA = 0x00617267  # b"gra\x00"
_SIG_MAS = 0x0073616D  # b"mas\x00"
_SIG_EXT = 1

_MIN_HEADER_SIZE = 0x14
_EXT_HEADER_SIZE = 0x18
_SUPPORTED_BPPS = frozenset((8, 24, 32))


@dataclass(frozen=True)
class _GraHeader:
    meta: ImageMeta
    packed_size: int
    unpacked_size: int
    stride: int
    data_offset: int


def _flip_strip_stride(
    raw: bytes,
    width: int,
    height: int,
    channels: int,
    stride: int,
) -> bytes:
    """Flip bottom-up rows to top-down order while stripping DWORD stride padding."""
    row_bytes = width * channels
    expected = stride * height
    if len(raw) < expected:
        raise CorruptArchiveError(
            f"GRA: unpacked buffer too short ({len(raw)} < {expected} bytes)"
        )
    out = bytearray(row_bytes * height)
    for y in range(height):
        src_offset = (height - 1 - y) * stride
        dst_offset = y * row_bytes
        out[dst_offset : dst_offset + row_bytes] = raw[
            src_offset : src_offset + row_bytes
        ]
    return bytes(out)


@register_image_decoder
class MnoVioletGraDecoder(NativeImageDecoder):
    """Decoder for M no Violet LZSS-compressed bottom-up GRA/MAS images."""

    tag: ClassVar[str] = "GRA"
    description: ClassVar[str] = "M no Violet image format"
    extensions: ClassVar[tuple[str, ...]] = ("gra", "mas")
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid M no Violet GRA/MAS header."""
        if reader.length >= 0 and reader.length < _MIN_HEADER_SIZE:
            return False
        try:
            self._parse_header(reader)
        except CorruptArchiveError:
            return False
        return True

    def _parse_header(self, reader: BinaryReader) -> _GraHeader:
        """Parse and validate the GRA/MAS header."""
        if reader.length >= 0 and reader.length < _MIN_HEADER_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: stream too short ({reader.length} < {_MIN_HEADER_SIZE} bytes)"
            )
        reader.seek(0)
        head = reader.read(_MIN_HEADER_SIZE)
        sign, width, height = struct.unpack_from("<III", head, 0)
        validate_image_dimensions(width, height, fmt=self.tag)

        if sign == _SIG_GRA:
            bpp = 24
            packed_size, unpacked_size = struct.unpack_from("<ii", head, 0x0C)
            data_offset = _MIN_HEADER_SIZE
        elif sign == _SIG_MAS:
            bpp = 8
            packed_size, unpacked_size = struct.unpack_from("<ii", head, 0x0C)
            data_offset = _MIN_HEADER_SIZE
        elif sign == _SIG_EXT:
            if reader.length >= 0 and reader.length < _EXT_HEADER_SIZE:
                raise CorruptArchiveError(
                    f"{self.tag}: extended header truncated "
                    f"({reader.length} < {_EXT_HEADER_SIZE} bytes)"
                )
            bpp, packed_size = struct.unpack_from("<ii", head, 0x0C)
            (unpacked_size,) = struct.unpack("<i", reader.read(4))
            data_offset = _EXT_HEADER_SIZE
        else:
            raise CorruptArchiveError(f"{self.tag}: invalid signature 0x{sign:08X}")

        if bpp not in _SUPPORTED_BPPS:
            raise CorruptArchiveError(f"{self.tag}: unsupported bpp {bpp}")
        if packed_size <= 0:
            raise CorruptArchiveError(f"{self.tag}: invalid packed_size {packed_size}")
        if unpacked_size <= 0:
            raise CorruptArchiveError(
                f"{self.tag}: invalid unpacked_size {unpacked_size}"
            )

        stride = ((width * bpp // 8) + 3) & ~3
        expected_unpacked = stride * height
        if unpacked_size < expected_unpacked:
            raise CorruptArchiveError(
                f"{self.tag}: unpacked_size {unpacked_size} smaller than "
                f"expected {expected_unpacked}"
            )

        meta = ImageMeta(width=width, height=height, bpp=bpp, format=self.tag)
        return _GraHeader(
            meta=meta,
            packed_size=packed_size,
            unpacked_size=unpacked_size,
            stride=stride,
            data_offset=data_offset,
        )

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read and validate M no Violet GRA/MAS header metadata."""
        return self._parse_header(reader).meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode an LZSS-compressed M no Violet GRA/MAS image into a top-down buffer."""
        header = self._parse_header(reader)
        meta = header.meta
        if (
            reader.length >= 0
            and header.data_offset + header.packed_size > reader.length
        ):
            raise CorruptArchiveError(
                f"{self.tag}: compressed payload truncated "
                f"(need {header.data_offset + header.packed_size}, have {reader.length})"
            )

        reader.seek(header.data_offset)
        compressed = reader.read(header.packed_size)
        raw = decompress_lzss(
            compressed,
            uncompressed_size=header.unpacked_size,
            frame_size=0x1000,
            frame_init_pos=0xFEE,
            frame_fill=0,
        )

        channels = meta.bpp // 8
        expected_unpacked = header.stride * meta.height
        if len(raw) < expected_unpacked:
            raise CorruptArchiveError(
                f"{self.tag}: truncated LZSS pixel data: got {len(raw)} bytes, "
                f"expected {expected_unpacked}"
            )

        top_down = _flip_strip_stride(
            raw, meta.width, meta.height, channels, header.stride
        )
        if meta.bpp == 32:
            mode = "RGBA"
            pixels = bgra_to_rgba(top_down)
        elif meta.bpp == 24:
            mode = "RGB"
            pixels = bgr_to_rgb(top_down)
        else:
            mode = "L"
            pixels = top_down

        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode=mode,
            pixels=pixels,
        )
