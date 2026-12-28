"""Pure-Python decoder for YU-RIS YCG compressed images."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import (
    DEFAULT_MAX_DECOMPRESS_SIZE,
    BinaryReader,
    safe_zlib_decompress,
)
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_YCG_SIGNATURE = b"YCG\x00"  # 0x00474359 LE
_YCG_HEADER_SIZE = 0x38
_METHOD_ZLIB = 1
_METHOD_YSSNP = 2


@dataclass(frozen=True)
class _YcgHeader:
    width: int
    height: int
    bpp: int
    compression_method: int
    unpacked_size_1: int
    compressed_size_1: int
    unpacked_size_2: int
    compressed_size_2: int


def _parse_header(reader: BinaryReader, fmt: str) -> _YcgHeader:
    """Read and validate the 0x38-byte YCG header."""
    if reader.length >= 0 and reader.length < _YCG_HEADER_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: truncated header ({reader.length} < {_YCG_HEADER_SIZE} bytes)"
        )
    reader.seek(0)
    header = reader.read(_YCG_HEADER_SIZE)
    if header[:4] != _YCG_SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid signature {header[:4]!r}, expected {_YCG_SIGNATURE!r}"
        )

    width, height, bpp, compression_method = struct.unpack_from("<IIii", header, 0x04)
    unpacked_size_1, compressed_size_1 = struct.unpack_from("<ii", header, 0x20)
    unpacked_size_2, compressed_size_2 = struct.unpack_from("<ii", header, 0x30)

    validate_image_dimensions(width, height, fmt=fmt)

    if bpp <= 0:
        raise CorruptArchiveError(f"{fmt}: invalid bit depth {bpp}")

    if unpacked_size_1 < 0 or unpacked_size_2 < 0:
        raise CorruptArchiveError(
            f"{fmt}: negative unpacked size ({unpacked_size_1}, {unpacked_size_2})"
        )
    if compressed_size_1 <= 0 or compressed_size_2 <= 0:
        raise CorruptArchiveError(
            f"{fmt}: invalid compressed size ({compressed_size_1}, {compressed_size_2})"
        )

    return _YcgHeader(
        width=width,
        height=height,
        bpp=bpp,
        compression_method=compression_method,
        unpacked_size_1=unpacked_size_1,
        compressed_size_1=compressed_size_1,
        unpacked_size_2=unpacked_size_2,
        compressed_size_2=compressed_size_2,
    )


def _decompress_chunk(compressed: bytes, expected_size: int, label: str) -> bytes:
    """Decompress a single zlib chunk and verify its exact unpacked length."""
    if expected_size > DEFAULT_MAX_DECOMPRESS_SIZE:
        raise CorruptArchiveError(
            f"YCG: {label} unpacked size {expected_size} exceeds limit {DEFAULT_MAX_DECOMPRESS_SIZE}"
        )
    if expected_size == 0:
        out = safe_zlib_decompress(compressed, max_size=1)
        if out:
            raise CorruptArchiveError(
                f"YCG: {label} decompressed size {len(out)} != expected 0"
            )
        return out
    out = safe_zlib_decompress(compressed, max_size=expected_size)
    if len(out) != expected_size:
        raise CorruptArchiveError(
            f"YCG: {label} decompressed size {len(out)} != expected {expected_size}"
        )
    return out


@register_image_decoder
class YurisYcgDecoder(NativeImageDecoder):
    """Decoder for YU-RIS YCG (dual zlib-compressed BGRA32) images."""

    tag: ClassVar[str] = "YCG"
    description: ClassVar[str] = "YU-RIS compressed image format"
    extensions: ClassVar[tuple[str, ...]] = ("ycg",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the YCG signature and full header."""
        if reader.length >= 0 and reader.length < _YCG_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_YCG_HEADER_SIZE)
        return len(header) >= _YCG_HEADER_SIZE and header[:4] == _YCG_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate YCG header metadata without decompressing pixels."""
        info = _parse_header(reader, self.tag)
        return ImageMeta(
            width=info.width,
            height=info.height,
            bpp=info.bpp,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decompress both zlib payloads and return a top-down RGBA DecodedImage."""
        info = _parse_header(reader, self.tag)

        if info.compression_method == _METHOD_YSSNP:
            raise CorruptArchiveError(
                f"{self.tag}: YSSnp compression (method 2) is not implemented"
            )
        if info.compression_method != _METHOD_ZLIB:
            raise CorruptArchiveError(
                f"{self.tag}: unsupported compression method {info.compression_method}"
            )

        expected_total = info.width * info.height * 4
        declared_total = info.unpacked_size_1 + info.unpacked_size_2
        if declared_total != expected_total:
            raise CorruptArchiveError(
                f"{self.tag}: unpacked chunk total {declared_total} != expected BGRA32 size {expected_total}"
            )

        end_offset = _YCG_HEADER_SIZE + info.compressed_size_1 + info.compressed_size_2
        if reader.length >= 0 and end_offset > reader.length:
            raise CorruptArchiveError(
                f"{self.tag}: compressed payload out of bounds ({end_offset} > {reader.length})"
            )

        reader.seek(_YCG_HEADER_SIZE)
        comp1 = reader.read(info.compressed_size_1)
        comp2 = reader.read(info.compressed_size_2)

        part1 = _decompress_chunk(comp1, info.unpacked_size_1, "chunk 1")
        part2 = _decompress_chunk(comp2, info.unpacked_size_2, "chunk 2")
        rgba = bgra_to_rgba(part1 + part2)

        return DecodedImage(
            width=info.width,
            height=info.height,
            mode="RGBA",
            pixels=rgba,
        )
