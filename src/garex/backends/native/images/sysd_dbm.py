"""Pure-Python decoder for SYSD engine DBM bitmap images."""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr_to_rgb,
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_DBM_SIGNATURES = frozenset({0x004D44, 0x014D44, 0x044D44})
_DBM_HEADER_SIZE = 0x18
_DBM_PAYLOAD_HEADER_SIZE = 9
_DBM_DATA_OFFSET = _DBM_HEADER_SIZE + _DBM_PAYLOAD_HEADER_SIZE
_DBM_BPP = 24
_DBM_CHANNELS = 3


@register_image_decoder
class SysdDbmDecoder(NativeImageDecoder):
    """Decoder for SYSD engine DBM (24-bpp raw/LZSS BGR) bitmap images."""

    tag: ClassVar[str] = "DBM"
    description: ClassVar[str] = "SYSD engine bitmap format"
    extensions: ClassVar[tuple[str, ...]] = ("dbm",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream has a valid DBM signature and matching file length."""
        if reader.length < _DBM_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_DBM_HEADER_SIZE)
        if len(header) < _DBM_HEADER_SIZE:
            return False
        sig, file_size = struct.unpack_from("<II", header, 0)
        return sig in _DBM_SIGNATURES and file_size == reader.length

    def _read_header(self, reader: BinaryReader) -> tuple[int, int]:
        """Validate the 24-byte DBM header and return ``(width, height)``."""
        if reader.length < _DBM_HEADER_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: stream too short for header ({reader.length} < {_DBM_HEADER_SIZE})"
            )
        reader.seek(0)
        header = reader.read(_DBM_HEADER_SIZE)
        sig, file_size = struct.unpack_from("<II", header, 0)
        if sig not in _DBM_SIGNATURES:
            raise CorruptArchiveError(
                f"{self.tag}: invalid signature 0x{sig:08X}"
            )
        if file_size != reader.length:
            raise CorruptArchiveError(
                f"{self.tag}: header file size {file_size} != stream length {reader.length}"
            )
        width, height = struct.unpack_from("<HH", header, 0x0A)
        validate_image_dimensions(width, height, fmt=self.tag)
        return width, height

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read DBM image dimensions and metadata without decoding pixels."""
        width, height = self._read_header(reader)
        return ImageMeta(
            width=width,
            height=height,
            bpp=_DBM_BPP,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode a DBM bitmap into a top-down RGB DecodedImage."""
        width, height = self._read_header(reader)
        if reader.length < _DBM_DATA_OFFSET:
            raise CorruptArchiveError(
                f"{self.tag}: stream too short for payload header "
                f"({reader.length} < {_DBM_DATA_OFFSET})"
            )

        reader.seek(_DBM_HEADER_SIZE)
        is_packed, raw_packed_size, unpacked_size = struct.unpack(
            "<BiI", reader.read(_DBM_PAYLOAD_HEADER_SIZE)
        )
        expected_size = width * height * _DBM_CHANNELS
        if unpacked_size < expected_size:
            raise CorruptArchiveError(
                f"{self.tag}: unpacked size {unpacked_size} < expected {expected_size}"
            )
        if unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: unpacked size {unpacked_size} exceeds limit "
                f"({DEFAULT_MAX_DECOMPRESS_SIZE} bytes)"
            )

        if is_packed != 0:
            packed_size = raw_packed_size - _DBM_PAYLOAD_HEADER_SIZE
            if packed_size < 0:
                raise CorruptArchiveError(
                    f"{self.tag}: invalid packed size {raw_packed_size}"
                )
            if _DBM_DATA_OFFSET + packed_size > reader.length:
                raise CorruptArchiveError(
                    f"{self.tag}: packed payload out of bounds "
                    f"(offset={_DBM_DATA_OFFSET}, size={packed_size}, total={reader.length})"
                )
            compressed = reader.read(packed_size)
            pixels = decompress_lzss(compressed, unpacked_size)
            if len(pixels) < expected_size:
                raise CorruptArchiveError(
                    f"{self.tag}: decompressed pixel buffer too short "
                    f"({len(pixels)} < {expected_size})"
                )
        else:
            if _DBM_DATA_OFFSET + unpacked_size > reader.length:
                raise CorruptArchiveError(
                    f"{self.tag}: raw payload out of bounds "
                    f"(offset={_DBM_DATA_OFFSET}, size={unpacked_size}, total={reader.length})"
                )
            pixels = reader.read(unpacked_size)

        rgb = bgr_to_rgb(pixels[:expected_size])
        top_down = flip_rows(rgb, width, height, _DBM_CHANNELS)
        return DecodedImage(
            width=width,
            height=height,
            mode="RGB",
            pixels=top_down,
        )
