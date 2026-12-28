"""MGF (Malie engine) image decoder (Pure Python, stdlib only).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Malie/ImageMGF.cs
- Specification: docs/formats/IMG_MGF.md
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
from garex.backends.native.images.psm import (
    PSM_SIGNATURE,
    PsmImageDecoder,
    _parse_ihdr,
)
from garex.errors import CorruptArchiveError

MGF_MAGIC_7 = b"MalieGF"
MGF_SIGNATURE = b"MalieGF\x00"
_SIG_LEN = 8


def _check_mgf_signature(reader: BinaryReader) -> None:
    if reader.length >= 0 and reader.length < _SIG_LEN:
        raise CorruptArchiveError(
            f"MGF: stream too short for signature ({reader.length} bytes)"
        )
    reader.seek(0)
    header = reader.read_exact(_SIG_LEN)
    if header[:7] != MGF_MAGIC_7:
        raise CorruptArchiveError(f"MGF: invalid signature {header!r}")


@register_image_decoder
class MalieMgfDecoder(NativeImageDecoder):
    """Decoder for Malie engine MGF images (8-byte 'MalieGF\\0' PNG wrapper)."""

    tag: ClassVar[str] = "MGF"
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = "Malie engine image format"
    extensions: ClassVar[tuple[str, ...]] = ("mgf",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length >= 0 and reader.length < _SIG_LEN:
            return False
        reader.seek(0)
        header = reader.peek(_SIG_LEN)
        return len(header) == _SIG_LEN and header[:7] == MGF_MAGIC_7

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        _check_mgf_signature(reader)
        width, height, _bit_depth, _color_type, _interlace, bpp = _parse_ihdr(reader)
        return ImageMeta(width=width, height=height, bpp=bpp, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        _check_mgf_signature(reader)
        remaining = reader.remaining()
        if remaining < 0:
            raise CorruptArchiveError("MGF: non-seekable stream length unknown")
        body = reader.read_exact(remaining)
        psm_reader = BinaryReader(PSM_SIGNATURE + body, name=reader.name)
        return PsmImageDecoder().decode(psm_reader)
