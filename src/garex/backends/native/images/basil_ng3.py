"""Pure-Python decoder for BasiL NG3 (24-bit BGR24 paletted/RLE) images."""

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
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_NG3_SIGNATURE = b"NG3\x00"
_NG3_HEADER_SIZE = 0x0C
_NG3_PALETTE_ENTRIES = 256
_NG3_PALETTE_SIZE = _NG3_PALETTE_ENTRIES * 3  # 0x300 bytes (BGR)


@dataclass(frozen=True)
class _Ng3Header:
    width: int
    height: int


def _parse_header(reader: BinaryReader, fmt: str) -> _Ng3Header:
    """Read and validate the 12-byte NG3 header."""
    reader.seek(0)
    header = reader.read(_NG3_HEADER_SIZE)
    if header[:4] != _NG3_SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid signature {header[:4]!r}, expected {_NG3_SIGNATURE!r}"
        )
    width, height = struct.unpack_from("<II", header, 4)
    validate_image_dimensions(width, height, fmt=fmt)
    return _Ng3Header(width=width, height=height)


def _decode_stream(
    stream: bytes,
    palette: bytes,
    total_bytes: int,
    fmt: str,
) -> bytes:
    """Decode an NG3 opcode stream into a bottom-up BGR24 pixel buffer."""
    pixels = bytearray(total_bytes)
    src = 0
    src_len = len(stream)
    dst = 0

    while dst < total_bytes:
        if src >= src_len:
            break
        ctl = stream[src]
        if ctl == 1:
            if src + 2 > src_len:
                raise CorruptArchiveError(
                    f"{fmt}: truncated palette-pixel opcode at stream offset {src}"
                )
            pal_off = stream[src + 1] * 3
            pixels[dst : dst + 3] = palette[pal_off : pal_off + 3]
            src += 2
            dst += 3
        elif ctl == 2:
            if src + 3 > src_len:
                raise CorruptArchiveError(
                    f"{fmt}: truncated palette-run opcode at stream offset {src}"
                )
            pal_off = stream[src + 1] * 3
            count = stream[src + 2]
            run_bytes = count * 3
            if dst + run_bytes > total_bytes:
                raise CorruptArchiveError(
                    f"{fmt}: RLE run of {count} pixels overflows output buffer "
                    f"({dst + run_bytes} > {total_bytes})"
                )
            if count > 0:
                pixels[dst : dst + run_bytes] = palette[pal_off : pal_off + 3] * count
                dst += run_bytes
            src += 3
        else:
            if src + 3 > src_len:
                raise CorruptArchiveError(
                    f"{fmt}: truncated literal pixel at stream offset {src}"
                )
            pixels[dst : dst + 3] = stream[src : src + 3]
            src += 3
            dst += 3

    return bytes(pixels)


@register_image_decoder
class BasilNg3Decoder(NativeImageDecoder):
    """Decoder for BasiL NG3 24-bit BGR24 images."""

    tag: ClassVar[str] = "NG3"
    description: ClassVar[str] = "BasiL image format"
    extensions: ClassVar[tuple[str, ...]] = ("ng3",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the NG3 signature and a full header."""
        if reader.length >= 0 and reader.length < _NG3_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_NG3_HEADER_SIZE)
        return len(header) >= _NG3_HEADER_SIZE and header[:4] == _NG3_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Read NG3 image dimensions and metadata without decoding pixels."""
        info = _parse_header(reader, self.tag)
        return ImageMeta(
            width=info.width,
            height=info.height,
            bpp=24,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode an NG3 image into a top-down RGB24 DecodedImage."""
        info = _parse_header(reader, self.tag)
        reader.seek(_NG3_HEADER_SIZE)
        palette = reader.read(_NG3_PALETTE_SIZE)
        if len(palette) != _NG3_PALETTE_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: truncated palette ({len(palette)} < {_NG3_PALETTE_SIZE})"
            )

        remaining = reader.remaining()
        stream = reader.read(remaining) if remaining > 0 else b""
        total_bytes = info.width * info.height * 3
        bgr_bottom_up = _decode_stream(stream, palette, total_bytes, self.tag)
        rgb_bottom_up = bgr_to_rgb(bgr_bottom_up)
        rgb_top_down = flip_rows(rgb_bottom_up, info.width, info.height, 3)

        return DecodedImage(
            width=info.width,
            height=info.height,
            mode="RGB",
            pixels=rgb_top_down,
        )
