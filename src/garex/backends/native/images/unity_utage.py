"""Pure-Python decoder for Unity/Utage encrypted image files (UTAGE).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Unity/Utage/ImageUTAGE.cs
- Specification: docs/formats/IMG_UTAGE.md
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.images.psm import PSM_SIGNATURE_4, PsmImageDecoder
from garex.errors import CorruptArchiveError, UnsupportedFormatError

UTAGE_KNOWN_KEY = b"InputOriginalKey"
UTAGE_PNG_SIGNATURE = 0x323E3EC0  # little-endian b"\xc0>>2" == b"\x89PNG" ^ b"Inpu"

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_PREFIX = b"\xff\xd8\xff"
_MIN_PROBE_LEN = 4

# JPEG SOF markers that carry image dimensions and component count
_JPEG_SOF_MARKERS = frozenset(
    {
        0xC0, 0xC1, 0xC2, 0xC3,
        0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB,
        0xCD, 0xCE, 0xCF,
    }
)
# Standalone JPEG markers with no payload length field
_JPEG_STANDALONE_MARKERS = frozenset({0xD8, 0xD9, *range(0xD0, 0xD8), 0x01})


def utage_xor_transform(
    data: bytes,
    key: bytes = UTAGE_KNOWN_KEY,
    offset: int = 0,
) -> bytes:
    """Apply UTAGE self-inverse conditional XOR cipher.

    Bytes equal to ``0x00`` or the active key byte are preserved unchanged;
    all other bytes are XORed with ``key[(offset + i) % len(key)]``.
    """
    if not key:
        raise ValueError("UTAGE cipher key must be non-empty")
    key_len = len(key)
    out = bytearray(data)
    for i, value in enumerate(out):
        k = key[(offset + i) % key_len]
        if value != 0 and value != k:
            out[i] = value ^ k
    return bytes(out)


def _read_all_bytes(reader: BinaryReader) -> bytes:
    reader.seek(0)
    remaining = reader.remaining()
    if remaining >= 0:
        return reader.read_exact(remaining)
    return reader.read(-1)


def _detect_inner_format(decrypted_head: bytes) -> str | None:
    if len(decrypted_head) >= len(_PNG_SIGNATURE) and decrypted_head.startswith(_PNG_SIGNATURE):
        return "PNG"
    if len(decrypted_head) >= len(_JPEG_PREFIX) and decrypted_head.startswith(_JPEG_PREFIX):
        return "JPEG"
    return None


def _parse_jpeg_meta(data: bytes, fmt: str) -> ImageMeta:
    """Parse width, height, and bit depth from a JPEG byte stream (stdlib only)."""
    total = len(data)
    if total < 4 or not data.startswith(_JPEG_PREFIX):
        raise CorruptArchiveError(f"{fmt}: invalid embedded JPEG signature")

    pos = 2
    while pos < total:
        if data[pos] != 0xFF:
            raise CorruptArchiveError(f"{fmt}: expected JPEG marker prefix at offset {pos}")
        while pos < total and data[pos] == 0xFF:
            pos += 1
        if pos >= total:
            break
        marker = data[pos]
        pos += 1

        if marker == 0xD9 or marker == 0xDA:  # EOI or SOS before SOF
            break
        if marker in _JPEG_STANDALONE_MARKERS:
            continue

        if pos + 2 > total:
            raise CorruptArchiveError(f"{fmt}: truncated JPEG segment length at offset {pos}")
        seg_len = struct.unpack_from(">H", data, pos)[0]
        if seg_len < 2 or pos + seg_len > total:
            raise CorruptArchiveError(
                f"{fmt}: invalid JPEG segment length {seg_len} at offset {pos}"
            )

        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 8:
                raise CorruptArchiveError(f"{fmt}: truncated JPEG SOF segment")
            precision = data[pos + 2]
            height, width, components = struct.unpack_from(">HHB", data, pos + 3)
            validate_image_dimensions(width, height, fmt=fmt)
            if precision <= 0 or components <= 0:
                raise CorruptArchiveError(
                    f"{fmt}: invalid JPEG precision={precision}, components={components}"
                )
            return ImageMeta(
                width=width,
                height=height,
                bpp=precision * components,
                format=fmt,
            )

        pos += seg_len

    raise CorruptArchiveError(f"{fmt}: JPEG SOF marker not found")


def _png_bytes_to_psm_reader(png_data: bytes, name: str) -> BinaryReader:
    """Convert decrypted PNG bytes to a PSM-header BinaryReader for pure-Python decoding."""
    psm_data = PSM_SIGNATURE_4 + png_data[4:]
    return BinaryReader(psm_data, name=name)


@register_image_decoder
class UtageImageDecoder(NativeImageDecoder):
    """Decoder for Unity/Utage encrypted PNG and JPEG images."""

    tag: ClassVar[str] = "UTAGE"
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = "Utage engine encrypted image"
    extensions: ClassVar[tuple[str, ...]] = ()
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream decrypts to a valid PNG or JPEG header."""
        if reader.length >= 0 and reader.length < _MIN_PROBE_LEN:
            return False
        reader.seek(0)
        head = reader.peek(len(_PNG_SIGNATURE))
        if len(head) < _MIN_PROBE_LEN:
            return False
        decrypted = utage_xor_transform(head)
        return _detect_inner_format(decrypted) is not None

    def _decrypt_and_identify(self, reader: BinaryReader) -> tuple[str, bytes]:
        raw = _read_all_bytes(reader)
        if len(raw) < _MIN_PROBE_LEN:
            raise CorruptArchiveError(
                f"{self.tag}: stream too short ({len(raw)} bytes)"
            )
        decrypted = utage_xor_transform(raw)
        inner_fmt = _detect_inner_format(decrypted)
        if inner_fmt is None:
            raise CorruptArchiveError(
                f"{self.tag}: invalid decrypted image signature {decrypted[:8]!r}"
            )
        return inner_fmt, decrypted

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Decrypt and read image metadata without decoding pixels."""
        inner_fmt, decrypted = self._decrypt_and_identify(reader)
        if inner_fmt == "JPEG":
            return _parse_jpeg_meta(decrypted, self.tag)

        psm_reader = _png_bytes_to_psm_reader(decrypted, reader.name)
        try:
            meta = PsmImageDecoder().read_meta(psm_reader)
        except CorruptArchiveError as exc:
            raise CorruptArchiveError(f"{self.tag}: {exc}") from exc
        return ImageMeta(
            width=meta.width,
            height=meta.height,
            bpp=meta.bpp,
            format=self.tag,
            offset_x=meta.offset_x,
            offset_y=meta.offset_y,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decrypt and decode the embedded image into a top-down DecodedImage."""
        inner_fmt, decrypted = self._decrypt_and_identify(reader)
        if inner_fmt == "JPEG":
            _parse_jpeg_meta(decrypted, self.tag)
            raise UnsupportedFormatError(
                f"{self.tag}: embedded JPEG decoding requires an external codec"
            )

        psm_reader = _png_bytes_to_psm_reader(decrypted, reader.name)
        try:
            return PsmImageDecoder().decode(psm_reader)
        except CorruptArchiveError as exc:
            raise CorruptArchiveError(f"{self.tag}: {exc}") from exc
