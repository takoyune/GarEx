"""Pure-Python decoder for HCSystem OPF images."""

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
from garex.errors import CorruptArchiveError

_SIGNATURE = b"OPF "
_HEADER_SIZE = 0x20
_SUPPORTED_BPP = {24: 3, 32: 4}


@dataclass(frozen=True)
class _OpfHeader:
    """Parsed and validated HCSystem OPF header fields."""

    width: int
    height: int
    bpp: int
    stride: int
    data_offset: int
    data_length: int


def _parse_header(reader: BinaryReader, *, fmt: str) -> _OpfHeader:
    """Read and validate the 32-byte OPF header."""
    reader.seek(0)
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
        )
    header = reader.read(_HEADER_SIZE)
    sig = header[:4]
    if sig != _SIGNATURE:
        raise CorruptArchiveError(f"{fmt}: invalid signature {sig!r}")

    width, height, bpp, stride, data_offset, data_length = struct.unpack_from(
        "<IIiiii", header, 4
    )
    validate_image_dimensions(width, height, fmt=fmt)

    channels = _SUPPORTED_BPP.get(bpp)
    if channels is None:
        raise CorruptArchiveError(f"{fmt}: unsupported color depth {bpp} bpp")
    if data_offset < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: invalid data offset {data_offset} (< {_HEADER_SIZE})"
        )
    if data_length <= 0:
        raise CorruptArchiveError(f"{fmt}: invalid data length {data_length}")

    row_bytes = width * channels
    if stride < row_bytes:
        raise CorruptArchiveError(
            f"{fmt}: stride {stride} smaller than row size {row_bytes}"
        )

    min_data_len = stride * (height - 1) + row_bytes
    if data_length < min_data_len:
        raise CorruptArchiveError(
            f"{fmt}: data length {data_length} smaller than required {min_data_len}"
        )
    if reader.length >= 0 and data_offset + data_length > reader.length:
        raise CorruptArchiveError(
            f"{fmt}: pixel data exceeds stream length "
            f"({data_offset + data_length} > {reader.length})"
        )

    return _OpfHeader(
        width=width,
        height=height,
        bpp=bpp,
        stride=stride,
        data_offset=data_offset,
        data_length=data_length,
    )


def _extract_rows(raw: bytes, width: int, height: int, stride: int, channels: int) -> bytes:
    """Strip optional per-row stride padding from raw pixel data."""
    row_bytes = width * channels
    if stride == row_bytes:
        return raw[: row_bytes * height]
    out = bytearray(row_bytes * height)
    for y in range(height):
        src_start = y * stride
        dst_start = y * row_bytes
        out[dst_start : dst_start + row_bytes] = raw[src_start : src_start + row_bytes]
    return bytes(out)


@register_image_decoder
class HCSystemOpfImageDecoder(NativeImageDecoder):
    """Decoder for uncompressed 24-bit BGR and 32-bit BGRA HCSystem OPF images."""

    tag: ClassVar[str] = "OPF"
    description: ClassVar[str] = "hcsystem engine image format"
    extensions: ClassVar[tuple[str, ...]] = ("opf",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a plausible OPF header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            header = reader.read(_HEADER_SIZE)
        except CorruptArchiveError:
            return False
        if header[:4] != _SIGNATURE:
            return False
        bpp = struct.unpack_from("<i", header, 0x0C)[0]
        data_offset = struct.unpack_from("<i", header, 0x14)[0]
        return bpp in _SUPPORTED_BPP and data_offset >= _HEADER_SIZE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate OPF header metadata without decoding pixels."""
        hdr = _parse_header(reader, fmt=self.tag)
        return ImageMeta(
            width=hdr.width,
            height=hdr.height,
            bpp=hdr.bpp,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode top-down BGR24 or BGRA32 OPF pixels into a DecodedImage."""
        hdr = _parse_header(reader, fmt=self.tag)
        channels = _SUPPORTED_BPP[hdr.bpp]
        reader.seek(hdr.data_offset)
        raw = reader.read(hdr.data_length)
        packed = _extract_rows(raw, hdr.width, hdr.height, hdr.stride, channels)

        if hdr.bpp == 24:
            return DecodedImage(
                width=hdr.width,
                height=hdr.height,
                mode="RGB",
                pixels=bgr_to_rgb(packed),
            )
        return DecodedImage(
            width=hdr.width,
            height=hdr.height,
            mode="RGBA",
            pixels=bgra_to_rgba(packed),
        )
