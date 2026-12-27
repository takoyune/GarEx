"""Pure-Python decoder for Rits engine HBM (16-bit BGR555) images."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import BinaryReader, safe_zlib_decompress
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr555_to_rgb,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_HBM_SIGNATURE = b"HBM\x00"
_HBM_HEADER_SIZE = 0x10
_HBM_COMPRESSED_DATA_OFFSET = 0x14
_HBM_FLAG_COMPRESSED = 0x10
_HBM_FLAG_FLIPPED = 0x20


@dataclass(frozen=True)
class _HbmHeader:
    width: int
    height: int
    is_compressed: bool
    is_flipped: bool


def _parse_header(reader: BinaryReader, fmt: str) -> _HbmHeader:
    """Read and validate the 16-byte HBM header."""
    reader.seek(0)
    header = reader.read(_HBM_HEADER_SIZE)
    if header[:4] != _HBM_SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid signature {header[:4]!r}, expected {_HBM_SIGNATURE!r}"
        )
    width, height = struct.unpack_from("<II", header, 4)
    validate_image_dimensions(width, height, fmt=fmt)
    flags = header[12]
    return _HbmHeader(
        width=width,
        height=height,
        is_compressed=bool(flags & _HBM_FLAG_COMPRESSED),
        is_flipped=bool(flags & _HBM_FLAG_FLIPPED),
    )


def _unpack_rows(
    raw: bytes,
    width: int,
    height: int,
    stride: int,
    *,
    is_flipped: bool,
) -> bytes:
    """Strip 4-byte row padding and reorder bottom-up rows into top-down order."""
    tight_stride = width * 2
    if not is_flipped and stride == tight_stride:
        return raw[: tight_stride * height]

    out = bytearray(tight_stride * height)
    if is_flipped:
        src = (height - 1) * stride
        dst = 0
        for _ in range(height):
            out[dst : dst + tight_stride] = raw[src : src + tight_stride]
            src -= stride
            dst += tight_stride
    else:
        src = 0
        dst = 0
        for _ in range(height):
            out[dst : dst + tight_stride] = raw[src : src + tight_stride]
            src += stride
            dst += tight_stride
    return bytes(out)


@register_image_decoder
class RitsHbmDecoder(NativeImageDecoder):
    """Decoder for Rits engine HBM 16-bit BGR555 images."""

    tag: ClassVar[str] = "HBM"
    description: ClassVar[str] = "Rit's image format"
    extensions: ClassVar[tuple[str, ...]] = ("hbm",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the HBM signature and a full header."""
        if reader.length >= 0 and reader.length < _HBM_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HBM_HEADER_SIZE)
        return len(header) >= _HBM_HEADER_SIZE and header[:4] == _HBM_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read HBM image dimensions and metadata without decoding pixels."""
        info = _parse_header(reader, self.tag)
        return ImageMeta(
            width=info.width,
            height=info.height,
            bpp=16,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode an HBM image into a top-down RGB24 DecodedImage."""
        info = _parse_header(reader, self.tag)
        stride = (2 * info.width + 3) & ~3
        expected_len = stride * info.height

        if info.is_compressed:
            if reader.length >= 0 and reader.length <= _HBM_COMPRESSED_DATA_OFFSET:
                raise CorruptArchiveError(
                    f"{self.tag}: missing compressed pixel payload"
                )
            reader.seek(_HBM_COMPRESSED_DATA_OFFSET)
            remaining = reader.remaining()
            if remaining == 0:
                raise CorruptArchiveError(
                    f"{self.tag}: missing compressed pixel payload"
                )
            compressed = reader.read(remaining) if remaining > 0 else reader._stream.read()
            raw = safe_zlib_decompress(compressed, max_size=expected_len)
            if len(raw) < expected_len:
                raise CorruptArchiveError(
                    f"{self.tag}: decompressed pixel buffer too short "
                    f"({len(raw)} < {expected_len})"
                )
        else:
            reader.seek(_HBM_HEADER_SIZE)
            raw = reader.read(expected_len)

        packed = _unpack_rows(
            raw,
            info.width,
            info.height,
            stride,
            is_flipped=info.is_flipped,
        )
        rgb = bgr555_to_rgb(packed)
        return DecodedImage(
            width=info.width,
            height=info.height,
            mode="RGB",
            pixels=rgb,
        )
