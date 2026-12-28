"""Pure-Python decoder for TamaSoft SUR (ESUR) LZSS-compressed BGRA32 images."""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    MAX_IMAGE_PIXELS,
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_SUR_SIGNATURE = b"ESUR"
_SUR_META_HEADER_SIZE = 0x10
_SUR_DATA_OFFSET = 0x20
_LZSS_FRAME_SIZE = 0x1000
_LZSS_FRAME_MASK = 0xFFF
_LZSS_INIT_POS = 0xFEE


def _unpack_lzss(data: bytes, output_size: int) -> bytes:
    """Decompress TamaSoft SUR's custom-offset LZSS stream."""
    output = bytearray(output_size)
    frame = bytearray(_LZSS_FRAME_SIZE)
    frame_pos = _LZSS_INIT_POS
    src = 0
    src_len = len(data)
    dst = 0
    ctl = 2

    while dst < output_size:
        ctl >>= 1
        if ctl == 1:
            if src >= src_len:
                raise CorruptArchiveError("SUR: unexpected end of LZSS stream")
            ctl = data[src] | 0x100
            src += 1
        if ctl & 1:
            if src >= src_len:
                raise CorruptArchiveError("SUR: unexpected end of LZSS stream")
            b = data[src]
            src += 1
            frame[frame_pos] = b
            frame_pos = (frame_pos + 1) & _LZSS_FRAME_MASK
            output[dst] = b
            dst += 1
        else:
            if src + 1 >= src_len:
                raise CorruptArchiveError("SUR: unexpected end of LZSS stream")
            lo = data[src]
            hi = data[src + 1]
            src += 2
            offset = (hi >> 4) | (lo << 4)
            count = min(3 + (hi & 0xF), output_size - dst)
            for _ in range(count):
                v = frame[offset]
                offset = (offset + 1) & _LZSS_FRAME_MASK
                frame[frame_pos] = v
                frame_pos = (frame_pos + 1) & _LZSS_FRAME_MASK
                output[dst] = v
                dst += 1

    return bytes(output)


@register_image_decoder
class TamaSoftSurImageDecoder(NativeImageDecoder):
    """Decoder for TamaSoft ADV system SUR images."""

    tag: ClassVar[str] = "SUR"
    description: ClassVar[str] = "TamaSoft ADV system image"
    extensions: ClassVar[tuple[str, ...]] = ("sur",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream has an ESUR signature and valid header dimensions."""
        if reader.length >= 0 and reader.length < _SUR_DATA_OFFSET:
            return False
        reader.seek(0)
        header = reader.peek(_SUR_META_HEADER_SIZE)
        if len(header) < _SUR_META_HEADER_SIZE or header[:4] != _SUR_SIGNATURE:
            return False
        width, height = struct.unpack_from("<II", header, 8)
        return (
            0 < width <= MAX_IMAGE_DIM
            and 0 < height <= MAX_IMAGE_DIM
            and width * height <= MAX_IMAGE_PIXELS
        )

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read SUR header dimensions without decompressing pixel data."""
        reader.seek(0)
        if reader.length >= 0 and reader.length < _SUR_META_HEADER_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: truncated header ({reader.length} < {_SUR_META_HEADER_SIZE})"
            )
        header = reader.read(_SUR_META_HEADER_SIZE)
        if header[:4] != _SUR_SIGNATURE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid signature {header[:4]!r}, expected {_SUR_SIGNATURE!r}"
            )
        width, height = struct.unpack_from("<II", header, 8)
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(width=width, height=height, bpp=32, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decompress and decode a SUR image into a top-down RGBA DecodedImage."""
        meta = self.read_meta(reader)
        if reader.length >= 0 and reader.length < _SUR_DATA_OFFSET:
            raise CorruptArchiveError(
                f"{self.tag}: truncated header ({reader.length} < {_SUR_DATA_OFFSET})"
            )
        reader.seek(_SUR_DATA_OFFSET)
        remaining = reader.remaining()
        if remaining == 0:
            raise CorruptArchiveError(f"{self.tag}: missing compressed pixel payload")
        payload = reader.read(remaining) if remaining > 0 else reader._stream.read()
        expected_size = meta.width * meta.height * 4
        bgra = _unpack_lzss(payload, expected_size)
        rgba = bgra_to_rgba(bgra)
        return DecodedImage(width=meta.width, height=meta.height, mode="RGBA", pixels=rgba)
