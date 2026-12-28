"""Pure-Python decoder for Crowd ZBM (SZDD LZSS-compressed XOR BMP) images.

Reference:
- https://github.com/morkt/GARbro/blob/master/ArcFormats/Crowd/ImageZBM.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_SZDD_SIGNATURE = b"SZDD"
_HEADER_SIZE = 0x0E
_META_INPUT_LIMIT = 100
_META_OUTPUT_SIZE = 54
_XOR_LIMIT = 100

_BMP_SIGNATURE = b"BM"
_BMP_FILE_HEADER_SIZE = 14
_BMP_CORE_HEADER_SIZE = 12
_BMP_INFO_HEADER_SIZE = 40
_BI_RGB = 0
_BI_BITFIELDS = 3
_SUPPORTED_BPPS = (1, 4, 8, 16, 24, 32)

_LZSS_FRAME_SIZE = 0x1000
_LZSS_FRAME_FILL = 0x20
_LZSS_FRAME_INIT_POS = _LZSS_FRAME_SIZE - 0x10


def _xor_prefix(data: bytes, count: int) -> bytes:
    """XOR the first ``min(count, len(data))`` bytes with 0xFF."""
    n = min(count, len(data))
    out = bytearray(data)
    for i in range(n):
        out[i] ^= 0xFF
    return bytes(out)


def _read_szdd_header(reader: BinaryReader, fmt: str) -> int:
    """Validate the 14-byte SZDD header and return ``data_length``."""
    reader.seek(0)
    header = reader.read(_HEADER_SIZE)
    if len(header) < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: truncated header ({len(header)} bytes, expected {_HEADER_SIZE})"
        )
    if header[:4] != _SZDD_SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid signature {header[:4]!r}, expected {_SZDD_SIGNATURE!r}"
        )
    data_length = struct.unpack_from("<i", header, 10)[0]
    return data_length


def _parse_bmp_header_meta(bmp_header: bytes, fmt: str) -> ImageMeta:
    """Parse width, height, and bpp from a 54-byte decrypted BMP header."""
    if len(bmp_header) < _BMP_FILE_HEADER_SIZE + _BMP_CORE_HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: decompressed BMP header too short ({len(bmp_header)} bytes)"
        )
    if bmp_header[:2] != _BMP_SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid embedded BMP signature {bmp_header[:2]!r}, expected {_BMP_SIGNATURE!r}"
        )

    dib_size = struct.unpack_from("<I", bmp_header, _BMP_FILE_HEADER_SIZE)[0]
    if dib_size != _BMP_CORE_HEADER_SIZE and dib_size < _BMP_INFO_HEADER_SIZE:
        raise CorruptArchiveError(f"{fmt}: unsupported BMP DIB header size {dib_size}")

    if dib_size == _BMP_CORE_HEADER_SIZE:
        width, height, _planes, bpp = struct.unpack_from(
            "<HHHH", bmp_header, _BMP_FILE_HEADER_SIZE + 4
        )
        compression = _BI_RGB
    else:
        if len(bmp_header) < _META_OUTPUT_SIZE:
            raise CorruptArchiveError(
                f"{fmt}: truncated BMP INFO header ({len(bmp_header)} < {_META_OUTPUT_SIZE})"
            )
        width, raw_h, _planes, bpp, compression = struct.unpack_from(
            "<iiHHI", bmp_header, _BMP_FILE_HEADER_SIZE + 4
        )
        height = abs(raw_h)

    validate_image_dimensions(width, height, fmt=fmt)

    if bpp not in _SUPPORTED_BPPS:
        raise CorruptArchiveError(f"{fmt}: unsupported BMP bit depth {bpp}")

    if compression == _BI_BITFIELDS:
        if bpp not in (16, 32):
            raise CorruptArchiveError(
                f"{fmt}: BI_BITFIELDS compression unsupported for {bpp}-bpp BMP"
            )
    elif compression != _BI_RGB:
        raise CorruptArchiveError(f"{fmt}: unsupported BMP compression {compression}")

    return ImageMeta(width=width, height=height, bpp=bpp, format=fmt)


@register_image_decoder
class CrowdZbmDecoder(NativeImageDecoder):
    """Decoder for Crowd ZBM (SZDD LZSS-compressed XOR-obfuscated BMP) images."""

    tag: ClassVar[str] = "ZBM"
    description: ClassVar[str] = "Crowd LZ-compressed bitmap"
    extensions: ClassVar[tuple[str, ...]] = (".zbm",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True for SZDD streams whose decompressed start XOR 0xFF is ``BM``."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        sample = reader.peek(_HEADER_SIZE + _META_INPUT_LIMIT)
        if len(sample) <= _HEADER_SIZE or sample[:4] != _SZDD_SIGNATURE:
            return False
        try:
            head = decompress_lzss(
                sample[_HEADER_SIZE:],
                2,
                frame_size=_LZSS_FRAME_SIZE,
                frame_init_pos=_LZSS_FRAME_INIT_POS,
                frame_fill=_LZSS_FRAME_FILL,
                max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
            )
        except CorruptArchiveError:
            return False
        return (
            len(head) >= 2
            and (head[0] ^ 0xFF) == _BMP_SIGNATURE[0]
            and (head[1] ^ 0xFF) == _BMP_SIGNATURE[1]
        )

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Decompress the first 54 bytes, XOR with 0xFF, and read BMP metadata."""
        _read_szdd_header(reader, self.tag)
        remaining = reader.remaining()
        if remaining == 0:
            raise CorruptArchiveError(f"{self.tag}: missing LZSS-compressed BMP payload")
        read_len = min(remaining, _META_INPUT_LIMIT) if remaining > 0 else _META_INPUT_LIMIT
        compressed = reader.read(read_len)
        if not compressed:
            raise CorruptArchiveError(f"{self.tag}: missing LZSS-compressed BMP payload")
        raw_header = decompress_lzss(
            compressed,
            _META_OUTPUT_SIZE,
            frame_size=_LZSS_FRAME_SIZE,
            frame_init_pos=_LZSS_FRAME_INIT_POS,
            frame_fill=_LZSS_FRAME_FILL,
            max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
        )
        if len(raw_header) < _META_OUTPUT_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: decompressed header too short ({len(raw_header)} < {_META_OUTPUT_SIZE})"
            )
        bmp_header = _xor_prefix(raw_header, _META_OUTPUT_SIZE)
        return _parse_bmp_header_meta(bmp_header, self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decompress the full BMP payload, XOR the first 100 bytes with 0xFF, and decode."""
        data_length = _read_szdd_header(reader, self.tag)
        if data_length <= 0 or data_length > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid uncompressed length {data_length}"
            )
        remaining = reader.remaining()
        if remaining == 0:
            raise CorruptArchiveError(f"{self.tag}: missing LZSS-compressed BMP payload")
        compressed = reader.read(remaining) if remaining > 0 else reader._stream.read()
        if not compressed:
            raise CorruptArchiveError(f"{self.tag}: missing LZSS-compressed BMP payload")
        raw_bmp = decompress_lzss(
            compressed,
            data_length,
            frame_size=_LZSS_FRAME_SIZE,
            frame_init_pos=_LZSS_FRAME_INIT_POS,
            frame_fill=_LZSS_FRAME_FILL,
            max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
        )
        bmp = _xor_prefix(raw_bmp, _XOR_LIMIT)
        # Lazy import so CrowdZbmDecoder registers before BmLzDecoder
        # (both share the b"SZDD" container signature).
        from garex.backends.native.images.lz_bm import _decode_bmp_pixels, _parse_bmp_info

        info = _parse_bmp_info(bmp, self.tag)
        return _decode_bmp_pixels(bmp, info, self.tag)
