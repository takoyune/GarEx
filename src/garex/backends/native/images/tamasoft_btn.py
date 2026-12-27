"""Pure-Python decoder for TamaSoft BTN/SUR button images."""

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

_BTN_SIGNATURE = b"EBTN"
_SUR_SIGNATURE = b"ESUR"
_BTN_MIN_HEADER = 0x08
_BTN_TABLE_OFFSET = 0x30
_SUR_META_SIZE = 0x10
_SUR_DATA_OFFSET = 0x20
_LZSS_FRAME_SIZE = 0x1000
_LZSS_FRAME_MASK = 0xFFF
_LZSS_INITIAL_POS = 0xFEE


def _unpack_tamasoft_lzss(data: bytes, expected_size: int) -> bytes:
    """Decompress TamaSoft SUR LZSS stream into `expected_size` bytes.

    Differs from standard LZSS by its 12-bit ring-buffer offset packing:
    ``offset = (hi >> 4) | (lo << 4)``.
    """
    out = bytearray(expected_size)
    frame = bytearray(_LZSS_FRAME_SIZE)
    frame_pos = _LZSS_INITIAL_POS
    src = 0
    src_len = len(data)
    dst = 0
    ctl = 2

    while dst < expected_size:
        ctl >>= 1
        if ctl == 1:
            if src >= src_len:
                raise CorruptArchiveError(
                    "BTN/SUR: unexpected end of LZSS stream reading control byte"
                )
            ctl = data[src] | 0x100
            src += 1

        if ctl & 1:
            if src >= src_len:
                raise CorruptArchiveError(
                    "BTN/SUR: unexpected end of LZSS stream reading literal byte"
                )
            b = data[src]
            src += 1
            frame[frame_pos] = b
            frame_pos = (frame_pos + 1) & _LZSS_FRAME_MASK
            out[dst] = b
            dst += 1
        else:
            if src + 1 >= src_len:
                raise CorruptArchiveError(
                    "BTN/SUR: unexpected end of LZSS stream reading match pair"
                )
            lo = data[src]
            hi = data[src + 1]
            src += 2
            offset = (hi >> 4) | (lo << 4)
            count = min(3 + (hi & 0x0F), expected_size - dst)
            for _ in range(count):
                v = frame[offset]
                offset = (offset + 1) & _LZSS_FRAME_MASK
                frame[frame_pos] = v
                frame_pos = (frame_pos + 1) & _LZSS_FRAME_MASK
                out[dst] = v
                dst += 1

    return bytes(out)


@register_image_decoder
class TamaSoftBtnImageDecoder(NativeImageDecoder):
    """Decoder for TamaSoft ADV system BTN/SUR button images."""

    tag: ClassVar[str] = "BTN/SUR"
    description: ClassVar[str] = "TamaSoft ADV system button image"
    extensions: ClassVar[tuple[str, ...]] = ("btn",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def _read_header(self, reader: BinaryReader) -> tuple[ImageMeta, int]:
        reader.seek(0)
        if reader.length >= 0 and reader.length < _BTN_MIN_HEADER:
            raise CorruptArchiveError(
                f"BTN/SUR: truncated header ({reader.length} < {_BTN_MIN_HEADER} bytes)"
            )
        sig = reader.read(4)
        if sig != _BTN_SIGNATURE:
            raise CorruptArchiveError(f"BTN/SUR: invalid signature {sig!r}")
        count = reader.read_i32_le()
        if count < 0:
            raise CorruptArchiveError(f"BTN/SUR: negative entry count {count}")

        sur_offset = _BTN_TABLE_OFFSET + count * 4
        if reader.length >= 0 and sur_offset + _SUR_META_SIZE > reader.length:
            raise CorruptArchiveError(
                f"BTN/SUR: embedded SUR offset 0x{sur_offset:X} out of bounds "
                f"(file size {reader.length})"
            )

        reader.seek(sur_offset)
        sur_header = reader.read(_SUR_META_SIZE)
        if sur_header[:4] != _SUR_SIGNATURE:
            raise CorruptArchiveError(
                f"BTN/SUR: invalid embedded SUR signature {sur_header[:4]!r}"
            )
        width, height = struct.unpack_from("<II", sur_header, 8)
        validate_image_dimensions(width, height, fmt=self.tag)
        meta = ImageMeta(width=width, height=height, bpp=32, format=self.tag)
        return meta, sur_offset

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid EBTN/ESUR header."""
        if reader.length >= 0 and reader.length < _BTN_TABLE_OFFSET + _SUR_META_SIZE:
            return False
        reader.seek(0)
        try:
            sig = reader.read(4)
            if sig != _BTN_SIGNATURE:
                return False
            count = reader.read_i32_le()
            if count < 0:
                return False
            sur_offset = _BTN_TABLE_OFFSET + count * 4
            if reader.length >= 0 and sur_offset + _SUR_META_SIZE > reader.length:
                return False
            reader.seek(sur_offset)
            return reader.read(4) == _SUR_SIGNATURE
        except CorruptArchiveError:
            return False

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate BTN header and embedded SUR image metadata."""
        meta, _ = self._read_header(reader)
        return meta

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decompress embedded SUR LZSS BGRA32 data into an RGBA DecodedImage."""
        meta, sur_offset = self._read_header(reader)
        data_offset = sur_offset + _SUR_DATA_OFFSET
        if reader.length >= 0 and data_offset > reader.length:
            raise CorruptArchiveError(
                f"BTN/SUR: truncated embedded SUR header "
                f"({reader.length} < {data_offset} bytes)"
            )
        reader.seek(data_offset)
        remaining = reader.remaining()
        compressed = reader.read(remaining) if remaining >= 0 else reader._stream.read()
        expected_size = meta.width * meta.height * 4
        raw_bgra = _unpack_tamasoft_lzss(compressed, expected_size)
        rgba = bgra_to_rgba(raw_bgra)
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGBA",
            pixels=rgba,
        )
