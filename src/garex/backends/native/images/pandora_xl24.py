"""Pure-Python decoder for Pandora.box XL24 images."""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr_to_rgb,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_XL24_SIGNATURE = b"XL24"
_XL24_HEADER_SIZE = 0x10


def _decode_xl24_pixels(
    reader: BinaryReader,
    width: int,
    height: int,
) -> bytes:
    """Decompress XL24 bottom-to-top delta-XOR BGR24 rows into top-down RGB24."""
    reader.seek(_XL24_HEADER_SIZE)
    stride = width * 3
    pixels = bytearray(height * stride)
    prev_line = 0
    cur_line = len(pixels) - stride

    while cur_line >= 0:
        dst = cur_line
        x = width
        while x > 0:
            ctl_bytes = reader.read(1)
            ctl = ctl_bytes[0]
            if ctl == 0x00:
                count = reader.read(1)[0] + 2
                if count > x:
                    raise CorruptArchiveError(
                        f"XL24: skip run {count} exceeds remaining row width {x}"
                    )
                dst += count * 3
                x -= count
            elif ctl == 0x01:
                dst += 3
                x -= 1
            elif ctl == 0x80:
                x = 0
            elif ctl == 0xFF:
                px = reader.read(3)
                end = dst + x * 3
                pixels[dst:end] = px * x
                x = 0
            elif ctl > 0x80:
                count = ctl - 0x80
                if count > x:
                    raise CorruptArchiveError(
                        f"XL24: repeat run {count} exceeds remaining row width {x}"
                    )
                px = reader.read(3)
                end = dst + count * 3
                pixels[dst:end] = px * count
                dst = end
                x -= count
            else:
                if ctl > x:
                    raise CorruptArchiveError(
                        f"XL24: literal run {ctl} exceeds remaining row width {x}"
                    )
                byte_count = ctl * 3
                chunk = reader.read(byte_count)
                pixels[dst : dst + byte_count] = chunk
                dst += byte_count
                x -= ctl

        if prev_line != 0:
            for i in range(stride):
                pixels[cur_line + i] ^= pixels[prev_line + i]
        prev_line = cur_line
        cur_line -= stride

    return bgr_to_rgb(bytes(pixels))


@register_image_decoder
class PandoraXl24Decoder(NativeImageDecoder):
    """Decoder for Pandora.box XL24 images."""

    tag: ClassVar[str] = "XL24"
    description: ClassVar[str] = '"Pandora.box" image format'
    extensions: ClassVar[tuple[str, ...]] = ("bmp",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the XL24 signature."""
        if reader.length >= 0 and reader.length < _XL24_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(4)
        return len(header) >= 4 and header[:4] == _XL24_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse XL24 header metadata and validate dimensions."""
        reader.seek(0)
        header = reader.read(_XL24_HEADER_SIZE)
        if header[:4] != _XL24_SIGNATURE:
            raise CorruptArchiveError(
                f"XL24: invalid signature {header[:4]!r}, expected {_XL24_SIGNATURE!r}"
            )
        width, height = struct.unpack_from("<II", header, 8)
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=24,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode an XL24 stream into a top-down RGB DecodedImage."""
        meta = self.read_meta(reader)
        pixels = _decode_xl24_pixels(reader, meta.width, meta.height)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGB",
            pixels=pixels,
        )
