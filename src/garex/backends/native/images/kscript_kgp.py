"""Pure-Python decoder for KScript KGP (GRPH) XOR-obfuscated PNG images."""

from __future__ import annotations

import struct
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

_KGP_SIGNATURE = b"GRPH"
_KGP_HEADER_SIZE = 0x1C
_KGP_BASE_DATA_OFFSET = 0x14
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_META_SIZE = 8 + 4 + 4 + 13 + 4  # signature + IHDR chunk (length, type, data, crc)


def _xor_bytes(data: bytes, key: int) -> bytes:
    """XOR a byte buffer with a single-byte key."""
    if key == 0 or not data:
        return data
    return bytes(b ^ key for b in data)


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
class KScriptKgpDecoder(NativeImageDecoder):
    """Decoder for KScript engine GRPH XOR-obfuscated PNG images."""

    tag: ClassVar[str] = "KGP"
    description: ClassVar[str] = "KScript image format"
    extensions: ClassVar[tuple[str, ...]] = ("kgp",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def _parse_header(self, reader: BinaryReader) -> tuple[int, int, int, int, int]:
        """Parse and validate KGP header.

        Returns `(key, data_offset, data_length, offset_x, offset_y)`.
        """
        if reader.length >= 0 and reader.length < _KGP_HEADER_SIZE:
            raise CorruptArchiveError(
                f"KGP: truncated header: need {_KGP_HEADER_SIZE} bytes, have {reader.length}"
            )
        reader.seek(0)
        header = reader.read(_KGP_HEADER_SIZE)
        if len(header) < _KGP_HEADER_SIZE:
            raise CorruptArchiveError(
                f"KGP: truncated header: need {_KGP_HEADER_SIZE} bytes, have {len(header)}"
            )
        if header[:4] != _KGP_SIGNATURE:
            raise CorruptArchiveError(
                f"KGP: invalid signature {header[:4]!r}, expected {_KGP_SIGNATURE!r}"
            )

        key = header[4] ^ header[5]
        data_length = struct.unpack_from("<i", header, 0x08)[0]
        if data_length < 0:
            raise CorruptArchiveError(f"KGP: negative data length {data_length}")

        data_offset = _KGP_BASE_DATA_OFFSET
        offset_x = 0
        offset_y = 0
        if header[0x0C] != 0:
            extra_size = struct.unpack_from("<i", header, 0x10)[0]
            if extra_size < 0:
                raise CorruptArchiveError(f"KGP: negative extra size {extra_size}")
            data_offset += (extra_size // 0x10) * 0x18
            offset_x, offset_y = struct.unpack_from("<ii", header, 0x14)

        if reader.length >= 0:
            if data_offset >= reader.length:
                raise CorruptArchiveError(
                    f"KGP: data offset 0x{data_offset:X} beyond stream length {reader.length}"
                )
            if data_offset + data_length > reader.length:
                raise CorruptArchiveError(
                    f"KGP: truncated payload: offset 0x{data_offset:X} + length {data_length} "
                    f"exceeds stream length {reader.length}"
                )

        return key, data_offset, data_length, offset_x, offset_y

    def _to_psm_reader(
        self,
        reader: BinaryReader,
        key: int,
        data_offset: int,
        *,
        max_bytes: int | None = None,
    ) -> BinaryReader:
        """XOR-decode embedded PNG data starting at `data_offset` and wrap as PSM."""
        reader.seek(data_offset)
        if max_bytes is None:
            raw = _read_remaining(reader)
        else:
            raw = reader.read(max_bytes)
        if len(raw) < len(_PNG_SIGNATURE):
            raise CorruptArchiveError(
                f"KGP: truncated embedded PNG signature: have {len(raw)} bytes"
            )
        decoded = _xor_bytes(raw, key)
        if decoded[:8] != _PNG_SIGNATURE:
            raise CorruptArchiveError(
                f"KGP: invalid embedded PNG signature {decoded[:8]!r}"
            )
        return BinaryReader(PSM_SIGNATURE + decoded[8:], name=reader.name)

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid GRPH header signature."""
        if reader.length >= 0 and reader.length < _KGP_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_KGP_HEADER_SIZE)
        return len(header) >= _KGP_HEADER_SIZE and header[:4] == _KGP_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse KGP header and embedded PNG IHDR metadata."""
        key, data_offset, _data_length, offset_x, offset_y = self._parse_header(reader)
        psm_reader = self._to_psm_reader(
            reader, key, data_offset, max_bytes=_PNG_META_SIZE
        )
        meta = PsmImageDecoder().read_meta(psm_reader)
        return ImageMeta(
            width=meta.width,
            height=meta.height,
            bpp=meta.bpp,
            format=self.tag,
            offset_x=offset_x,
            offset_y=offset_y,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode XOR-obfuscated embedded PNG into a top-down DecodedImage."""
        key, data_offset, _data_length, offset_x, offset_y = self._parse_header(reader)
        psm_reader = self._to_psm_reader(reader, key, data_offset)
        image = PsmImageDecoder().decode(psm_reader)
        return DecodedImage(
            width=image.width,
            height=image.height,
            mode=image.mode,
            pixels=image.pixels,
            offset_x=offset_x,
            offset_y=offset_y,
        )
