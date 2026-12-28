"""Xuse/Eternal P/4AG obfuscated PNG image decoder (Pure Python, stdlib only).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Xuse/ImageP.cs
- Specification: docs/formats/IMG_P_4AG.md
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
from garex.backends.native.images.psm import PsmImageDecoder
from garex.errors import CorruptArchiveError

# 0x0A0D474E little-endian ('NG\r\n') followed by remaining PNG magic '\x1a\n'.
P4AG_SIGNATURE_4 = b"NG\r\n"
P4AG_SIGNATURE = b"NG\r\n\x1a\n"
_SIG_LEN = len(P4AG_SIGNATURE)  # 6
_IHDR_CHUNK_LEN = 4 + 4 + 13 + 4  # length + type + 13-byte payload + CRC
_PSM_PREFIX = b"\xedP"


def _check_p4ag_signature(reader: BinaryReader, fmt: str) -> None:
    if reader.length >= 0 and reader.length < _SIG_LEN:
        raise CorruptArchiveError(
            f"{fmt}: stream too short for signature ({reader.length} bytes)"
        )
    reader.seek(0)
    sig = reader.read_exact(_SIG_LEN)
    if sig != P4AG_SIGNATURE:
        raise CorruptArchiveError(f"{fmt}: invalid signature {sig!r}")


def _wrap_as_psm(
    reader: BinaryReader,
    fmt: str,
    *,
    max_body_bytes: int | None = None,
) -> BinaryReader:
    _check_p4ag_signature(reader, fmt)
    rem = reader.remaining()
    if rem < 0:
        raise CorruptArchiveError(f"{fmt}: stream length must be known")
    to_read = rem if max_body_bytes is None else min(rem, max_body_bytes)
    body = reader.read_exact(to_read)
    return BinaryReader(_PSM_PREFIX + P4AG_SIGNATURE + body, name=reader.name)


@register_image_decoder
class XuseP4agDecoder(NativeImageDecoder):
    """Decoder for Xuse/Eternal P/4AG images (PNG with first 2 bytes stripped)."""

    tag: ClassVar[str] = "P/4AG"
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = "Xuse/Eternal obfuscated PNG image"
    extensions: ClassVar[tuple[str, ...]] = ()
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length >= 0 and reader.length < _SIG_LEN:
            return False
        reader.seek(0)
        return reader.peek(_SIG_LEN) == P4AG_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        psm_reader = _wrap_as_psm(reader, self.tag, max_body_bytes=_IHDR_CHUNK_LEN)
        meta = PsmImageDecoder().read_meta(psm_reader)
        return ImageMeta(
            width=meta.width,
            height=meta.height,
            bpp=meta.bpp,
            format=self.tag,
            offset_x=meta.offset_x,
            offset_y=meta.offset_y,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        psm_reader = _wrap_as_psm(reader, self.tag)
        return PsmImageDecoder().decode(psm_reader)
