"""Pure-Python decoder for Ikura D.O. VRS/DO (.vrs) 8-bit paletted images."""

from __future__ import annotations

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

_SIGNATURE = b"DO\x00\x00"  # uint32 LE 0x00004F44 ('DO')
_HEADER_SIZE = 8
_PALETTE_OFFSET = 12
_PALETTE_SIZE = 0x300  # 256 * 3 bytes (B, R, G)
_BPP = 8


def _read_palette_rgb(reader: BinaryReader) -> bytes:
    """Read a 256-entry (B, R, G) palette and return 768 bytes in RGB order."""
    if reader.length >= 0 and reader.length < _PALETTE_OFFSET + _PALETTE_SIZE:
        raise CorruptArchiveError(
            f"VRS/DO: truncated palette ({reader.length} < {_PALETTE_OFFSET + _PALETTE_SIZE} bytes)"
        )
    reader.seek(_PALETTE_OFFSET)
    raw = reader.read(_PALETTE_SIZE)
    if len(raw) != _PALETTE_SIZE:
        raise CorruptArchiveError(
            f"VRS/DO: truncated palette ({len(raw)} < {_PALETTE_SIZE} bytes)"
        )
    rgb = bytearray(_PALETTE_SIZE)
    for i in range(256):
        src = i * 3
        rgb[src] = raw[src + 1]
        rgb[src + 1] = raw[src + 2]
        rgb[src + 2] = raw[src]
    return bytes(rgb)


def _unpack_indices(reader: BinaryReader, total_pixels: int) -> bytes:
    """Decompress the VRS/DO control-byte LZSS/RLE indexed pixel stream."""
    output = bytearray(total_pixels)
    dst = 0
    while dst < total_pixels:
        ctl = reader.read_u8()
        if (ctl & 0xC0) == 0:
            count = ctl & 0x3F
            if count == 0:
                count = reader.read_u8() + 0x40
            if dst + count > total_pixels:
                raise CorruptArchiveError(
                    f"VRS/DO: literal run overflows output ({dst + count} > {total_pixels})"
                )
            chunk = reader.read(count)
            if len(chunk) != count:
                raise CorruptArchiveError(
                    f"VRS/DO: truncated literal run ({len(chunk)} < {count} bytes)"
                )
            output[dst : dst + count] = chunk
        elif (ctl & 0x80) == 0:
            count = ctl & 0x3F
            if count == 0:
                count = reader.read_u8() + 0x40
            count += 1
            if dst == 0:
                raise CorruptArchiveError("VRS/DO: RLE run at start of output stream")
            if dst + count > total_pixels:
                raise CorruptArchiveError(
                    f"VRS/DO: RLE run overflows output ({dst + count} > {total_pixels})"
                )
            fill = output[dst - 1]
            output[dst : dst + count] = bytes((fill,)) * count
        else:
            offset = (reader.read_u8() | ((ctl & 0x0F) << 8)) + 1
            count = (ctl >> 4) & 7
            if count == 0:
                count = reader.read_u8() + 8
            count += 2
            if offset > dst:
                raise CorruptArchiveError(
                    f"VRS/DO: back-reference offset {offset} exceeds output position {dst}"
                )
            if dst + count > total_pixels:
                raise CorruptArchiveError(
                    f"VRS/DO: back-reference overflows output ({dst + count} > {total_pixels})"
                )
            src = dst - offset
            for i in range(count):
                output[dst + i] = output[src + i]
        dst += count
    return bytes(output)


def _apply_rgb_palette(indices: bytes, palette_rgb: bytes) -> bytes:
    """Expand 8-bit palette indices using a 768-byte RGB palette."""
    out = bytearray(len(indices) * 3)
    dst = 0
    for idx in indices:
        p = idx * 3
        out[dst] = palette_rgb[p]
        out[dst + 1] = palette_rgb[p + 1]
        out[dst + 2] = palette_rgb[p + 2]
        dst += 3
    return bytes(out)


@register_image_decoder
class IkuraVrsDoImageDecoder(NativeImageDecoder):
    """Decoder for Ikura D.O. VRS/DO compressed 8-bit paletted images."""

    tag: ClassVar[str] = "VRS/DO"
    description: ClassVar[str] = "D.O. image format"
    extensions: ClassVar[tuple[str, ...]] = ("vrs",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid VRS/DO header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            sig = reader.read(4)
            if sig != _SIGNATURE:
                return False
            width = reader.read_u16_le()
            height = reader.read_u16_le()
        except CorruptArchiveError:
            return False
        if width <= 0 or height <= 0:
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 8-byte VRS/DO image header."""
        reader.seek(0)
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"VRS/DO: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        sig = reader.read(4)
        if sig != _SIGNATURE:
            raise CorruptArchiveError(f"VRS/DO: invalid signature {sig!r}")
        width = reader.read_u16_le()
        height = reader.read_u16_le()
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(
            width=width,
            height=height,
            bpp=_BPP,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode compressed 8-bit indexed pixels into a top-down RGB DecodedImage."""
        meta = self.read_meta(reader)
        palette_rgb = _read_palette_rgb(reader)
        indices = _unpack_indices(reader, meta.width * meta.height)
        rgb = _apply_rgb_palette(indices, palette_rgb)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGB",
            pixels=rgb,
        )
