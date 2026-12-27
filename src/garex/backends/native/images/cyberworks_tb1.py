"""Pure-Python decoder for TinkerBell (Cyberworks) TB1 images."""

from __future__ import annotations

from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr_to_rgb,
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_SIGNATURE = b"LEAF"
_SUBTYPE = b"64K"
_META_HEADER_SIZE = 0x14
_DATA_OFFSET = 0x18
_OFFSET_WIDTH = 0x0C
_OFFSET_HEIGHT = 0x0E
_OFFSET_BPP = 0x10
_SUPPORTED_BPP = 24
_FRAME_SIZE = 0x1000
_FRAME_MASK = _FRAME_SIZE - 1
_FRAME_INIT_POS = 0xFEE


def _parse_tb1_header(reader: BinaryReader, fmt: str) -> ImageMeta:
    """Read and validate the TB1 header."""
    reader.seek(0)
    if reader.length >= 0 and reader.length < _META_HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: truncated header ({reader.length} < {_META_HEADER_SIZE} bytes)"
        )
    header = reader.read(_META_HEADER_SIZE)
    sig = header[:4]
    if sig != _SIGNATURE:
        raise CorruptArchiveError(f"{fmt}: invalid signature {sig!r}")
    subtype = header[4:7]
    if subtype != _SUBTYPE:
        raise CorruptArchiveError(f"{fmt}: invalid subtype {subtype!r}")
    bpp = int.from_bytes(header[_OFFSET_BPP : _OFFSET_BPP + 2], "little")
    if bpp != _SUPPORTED_BPP:
        raise CorruptArchiveError(f"{fmt}: unsupported bpp {bpp} (expected {_SUPPORTED_BPP})")
    width = int.from_bytes(header[_OFFSET_WIDTH : _OFFSET_WIDTH + 2], "little")
    height = int.from_bytes(header[_OFFSET_HEIGHT : _OFFSET_HEIGHT + 2], "little")
    validate_image_dimensions(width, height, fmt=fmt)
    return ImageMeta(width=width, height=height, bpp=bpp, format=fmt)


def _unpack_tb1_lzss(reader: BinaryReader, output_size: int) -> bytes:
    """Unpack TB1 inverted-bit, MSB-first LZSS stream into exactly ``output_size`` bytes."""
    frame = bytearray(_FRAME_SIZE)
    frame_pos = _FRAME_INIT_POS
    out = bytearray(output_size)
    bits = 0
    bit_mask = 0
    dst = 0

    while dst < output_size:
        bit_mask >>= 1
        if bit_mask == 0:
            bits = (~reader.read_u8()) & 0xFF
            bit_mask = 0x80
        if bits & bit_mask:
            val = (~reader.read_u8()) & 0xFF
            out[dst] = frame[frame_pos] = val
            dst += 1
            frame_pos = (frame_pos + 1) & _FRAME_MASK
        else:
            word = (~reader.read_u16_le()) & 0xFFFF
            count = min((word & 0x0F) + 3, output_size - dst)
            offset = (word >> 4) & _FRAME_MASK
            for _ in range(count):
                val = frame[offset]
                offset = (offset + 1) & _FRAME_MASK
                out[dst] = frame[frame_pos] = val
                dst += 1
                frame_pos = (frame_pos + 1) & _FRAME_MASK

    return bytes(out)


@register_image_decoder
class CyberworksTb1ImageDecoder(NativeImageDecoder):
    """Decoder for TinkerBell (Cyberworks) 24-bit LZSS-compressed TB1 images."""

    tag: ClassVar[str] = "TB1"
    description: ClassVar[str] = "TinkerBell image format"
    extensions: ClassVar[tuple[str, ...]] = ("tb1",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid TB1 header."""
        if reader.length >= 0 and reader.length < _META_HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            _parse_tb1_header(reader, self.tag)
        except CorruptArchiveError:
            return False
        return True

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate TB1 image metadata."""
        return _parse_tb1_header(reader, self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode compressed bottom-up BGR24 TB1 pixels into top-down RGB24."""
        meta = _parse_tb1_header(reader, self.tag)
        if reader.length >= 0 and reader.length < _DATA_OFFSET:
            raise CorruptArchiveError(
                f"{self.tag}: truncated file before pixel stream "
                f"({reader.length} < {_DATA_OFFSET} bytes)"
            )
        reader.seek(_DATA_OFFSET)
        stride = meta.width * 3
        packed_size = stride * meta.height
        raw_bgr = _unpack_tb1_lzss(reader, packed_size)
        top_down_bgr = flip_rows(raw_bgr, meta.width, meta.height, 3)
        rgb = bgr_to_rgb(top_down_bgr)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGB",
            pixels=rgb,
        )
