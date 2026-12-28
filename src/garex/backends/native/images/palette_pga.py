"""PGA (Palette) obfuscated PNG image decoder (Pure Python, stdlib only).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Palette/ImagePGA.cs
- Specification: docs/formats/IMG_PGA.md
"""

from __future__ import annotations

from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
)
from garex.backends.native.images.psm import PSM_SIGNATURE, PsmImageDecoder
from garex.errors import CorruptArchiveError

PGA_SIGNATURE = b"PGAP"  # 0x50414750 little-endian
_PGA_XOR_KEY = b"PGAECODE"
_PGA_HEADER_LEN = 11  # b"PGA" (3) + XORed IHDR length & type (8)
_PGA_META_READ_LEN = _PGA_HEADER_LEN + 13 + 4  # + IHDR payload (13) + CRC (4)


def _deobfuscate_header(reader: BinaryReader) -> bytes:
    """Validate PGA signature and reconstruct the 16-byte PSM-prefixed header."""
    if reader.length >= 0 and reader.length < _PGA_HEADER_LEN:
        raise CorruptArchiveError(
            f"PGA: stream too short for header ({reader.length} bytes)"
        )
    reader.seek(0)
    header = reader.read_exact(_PGA_HEADER_LEN)
    if header[:4] != PGA_SIGNATURE:
        raise CorruptArchiveError(f"PGA: invalid signature {header[:4]!r}")
    ihdr_head = bytes(header[3 + i] ^ _PGA_XOR_KEY[i] for i in range(8))
    return PSM_SIGNATURE + ihdr_head


def _read_remaining(reader: BinaryReader) -> bytes:
    """Read all remaining bytes from reader (supports unknown-length streams)."""
    rem = reader.remaining()
    if rem >= 0:
        return reader.read_exact(rem)
    chunks: list[bytes] = []
    while True:
        chunk = reader._stream.read(65536)
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


@register_image_decoder
class PgaImageDecoder(NativeImageDecoder):
    """Decoder for Palette PGA obfuscated PNG images."""

    tag: ClassVar[str] = "PGA"
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = "Palette obfuscated PNG image"
    extensions: ClassVar[tuple[str, ...]] = ("pga",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length >= 0 and reader.length < _PGA_HEADER_LEN:
            return False
        reader.seek(0)
        return reader.peek(4) == PGA_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        prefix = _deobfuscate_header(reader)
        tail_len = _PGA_META_READ_LEN - _PGA_HEADER_LEN
        rem = reader.remaining()
        if rem >= 0 and rem < tail_len:
            raise CorruptArchiveError(
                f"PGA: stream too short for IHDR chunk ({_PGA_HEADER_LEN + rem} bytes)"
            )
        ihdr_tail = reader.read_exact(tail_len)
        meta = PsmImageDecoder().read_meta(BinaryReader(prefix + ihdr_tail))
        return ImageMeta(
            width=meta.width,
            height=meta.height,
            bpp=meta.bpp,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        prefix = _deobfuscate_header(reader)
        body = _read_remaining(reader)
        return PsmImageDecoder().decode(BinaryReader(prefix + body))
