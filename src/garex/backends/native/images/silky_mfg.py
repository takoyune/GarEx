"""Native pure-Python decoder for Silky's MFG RGB image format.

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ImageMFG.cs
"""

from __future__ import annotations

import io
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

_HEADER_SIZE = 0x14
_SIGNATURES = frozenset((b"MFG_", b"MFGA", b"MFGC"))
_TYPE_PLAIN = ord("_")


@dataclass(frozen=True)
class _MfgHeader:
    img_type: int
    data_size: int
    width: int
    height: int
    stride: int
    bpp: int


def _parse_header(reader: BinaryReader) -> _MfgHeader:
    """Parse and validate the 20-byte MFG header."""
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"MFG: header truncated ({reader.length} bytes, need {_HEADER_SIZE})"
        )
    reader.seek(0)
    sig = reader.read(4)
    if sig not in _SIGNATURES:
        raise CorruptArchiveError(
            f"MFG: invalid signature {sig!r} (expected one of b'MFG_', b'MFGA', b'MFGC')"
        )
    img_type = sig[3]
    data_size = reader.read_u32_le()
    width = reader.read_u32_le()
    height = reader.read_u32_le()
    stride = reader.read_u32_le()

    validate_image_dimensions(width, height, fmt="MFG")

    if stride < width:
        raise CorruptArchiveError(f"MFG: stride {stride} is smaller than width {width}")
    if stride * height != data_size:
        raise CorruptArchiveError(
            f"MFG: data_size {data_size} does not match stride*height ({stride * height})"
        )

    bpp = (stride * 8) // width
    if bpp not in (24, 32):
        raise CorruptArchiveError(f"MFG: unsupported bit depth {bpp}")

    channels = bpp // 8
    if stride < width * channels:
        raise CorruptArchiveError(
            f"MFG: stride {stride} is smaller than row byte size {width * channels}"
        )

    return _MfgHeader(
        img_type=img_type,
        data_size=data_size,
        width=width,
        height=height,
        stride=stride,
        bpp=bpp,
    )


@register_image_decoder
class SilkyMfgDecoder(NativeImageDecoder):
    """Decoder for Silky's MFG RGB/RGBA image format."""

    tag: ClassVar[str] = "MFG"
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = "Silky's RGB image format"
    extensions: ClassVar[tuple[str, ...]] = (".mfp",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        return reader.read(4) in _SIGNATURES

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        header = _parse_header(reader)
        return ImageMeta(
            width=header.width,
            height=header.height,
            bpp=header.bpp,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        header = _parse_header(reader)
        reader.seek(_HEADER_SIZE)

        if header.img_type != _TYPE_PLAIN:
            for row in range(header.height):
                count = reader.read_u32_le()
                skip_bytes = count * 8
                if reader.length >= 0 and reader.tell() + skip_bytes > reader.length:
                    raise CorruptArchiveError(
                        f"MFG: row {row} skip table out of bounds "
                        f"(skip {skip_bytes} bytes at offset {reader.tell()}, size {reader.length})"
                    )
                reader.seek(skip_bytes, io.SEEK_CUR)

        raw = reader.read(header.data_size)
        channels = header.bpp // 8
        row_bytes = header.width * channels
        if header.stride == row_bytes:
            packed = raw
        else:
            packed = b"".join(
                raw[y * header.stride : y * header.stride + row_bytes]
                for y in range(header.height)
            )

        if header.bpp == 24:
            return DecodedImage(
                width=header.width,
                height=header.height,
                mode="RGB",
                pixels=bgr_to_rgb(packed),
            )
        return DecodedImage(
            width=header.width,
            height=header.height,
            mode="RGBA",
            pixels=bgra_to_rgba(packed),
        )
