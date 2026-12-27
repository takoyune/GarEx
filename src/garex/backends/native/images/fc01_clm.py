"""Pure-Python decoder for FC01 (F&C Co.) CLM image files."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import DEFAULT_MAX_DECOMPRESS_SIZE, BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    apply_palette_indexed,
    bgr_to_rgb,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_SIGNATURE = b"CLM "
_VERSION = b"1.00"
_HEADER_SIZE = 0x40
_PALETTE_COLORS = 256
_PALETTE_BYTES = _PALETTE_COLORS * 4
_SUPPORTED_BPPS = (8, 24, 32)

_LZSS_FRAME_SIZE = 0x1000
_LZSS_FRAME_INIT_POS = 0xFEE


@dataclass(frozen=True)
class _ClmHeader:
    width: int
    height: int
    bpp: int
    data_offset: int
    unpacked_size: int


def _decompress_mrg_lzss(
    data: bytes,
    output_length: int,
    *,
    max_size: int = DEFAULT_MAX_DECOMPRESS_SIZE,
) -> bytes:
    """Decompress an FC01 modified LZSS stream (MrgLzssReader).

    Unlike standard Okumura 1989 LZSS, the 16-bit little-endian back-reference
    word encodes the 12-bit ring-buffer offset in bits 0..11 and ``count - 3``
    in bits 12..15.
    """
    if output_length < 0 or output_length > max_size:
        raise CorruptArchiveError(
            f"CLM: unpacked size {output_length} exceeds allowed limit ({max_size} bytes)"
        )

    frame = bytearray(_LZSS_FRAME_SIZE)
    frame_mask = _LZSS_FRAME_SIZE - 1
    frame_pos = _LZSS_FRAME_INIT_POS
    out = bytearray()
    in_pos = 0
    in_len = len(data)

    while in_pos < in_len and len(out) < output_length:
        ctl = data[in_pos]
        in_pos += 1
        bit = 1
        while in_pos < in_len and bit != 0x100:
            if len(out) >= output_length:
                return bytes(out)
            if ctl & bit:
                b = data[in_pos]
                in_pos += 1
                frame[frame_pos] = b
                frame_pos = (frame_pos + 1) & frame_mask
                out.append(b)
            else:
                if in_pos + 1 >= in_len:
                    return bytes(out)
                word = data[in_pos] | (data[in_pos + 1] << 8)
                in_pos += 2
                offset = word & frame_mask
                count = (word >> 12) + 3
                for _ in range(count):
                    if len(out) >= output_length:
                        break
                    v = frame[offset]
                    offset = (offset + 1) & frame_mask
                    frame[frame_pos] = v
                    frame_pos = (frame_pos + 1) & frame_mask
                    out.append(v)
            bit <<= 1

    return bytes(out)


@register_image_decoder
class Fc01ClmImageDecoder(NativeImageDecoder):
    """Decoder for F&C Co. (FC01) CLM LZSS-compressed images."""

    tag: ClassVar[str] = "CLM"
    description: ClassVar[str] = "F&C Co. image format"
    extensions: ClassVar[tuple[str, ...]] = ("clm",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a valid CLM 1.00 header."""
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        try:
            header = reader.read(_HEADER_SIZE)
        except CorruptArchiveError:
            return False
        if header[:4] != _SIGNATURE or header[4:8] != _VERSION:
            return False
        data_offset = struct.unpack_from("<I", header, 0x10)[0]
        return data_offset >= _HEADER_SIZE

    def _parse_header(self, reader: BinaryReader) -> _ClmHeader:
        reader.seek(0)
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"CLM: truncated header ({reader.length} < {_HEADER_SIZE} bytes)"
            )
        header = reader.read(_HEADER_SIZE)
        if header[:4] != _SIGNATURE:
            raise CorruptArchiveError(f"CLM: invalid signature {header[:4]!r}")
        if header[4:8] != _VERSION:
            raise CorruptArchiveError(
                f"CLM: unsupported version {header[4:8]!r} (expected {_VERSION!r})"
            )
        data_offset = struct.unpack_from("<I", header, 0x10)[0]
        if data_offset < _HEADER_SIZE:
            raise CorruptArchiveError(
                f"CLM: invalid data offset 0x{data_offset:X} (< 0x{_HEADER_SIZE:X})"
            )
        if reader.length >= 0 and data_offset > reader.length:
            raise CorruptArchiveError(
                f"CLM: data offset 0x{data_offset:X} beyond stream length 0x{reader.length:X}"
            )
        width, height = struct.unpack_from("<II", header, 0x1C)
        bpp, unpacked_size = struct.unpack_from("<ii", header, 0x24)
        validate_image_dimensions(width, height, fmt=self.tag)
        if bpp not in _SUPPORTED_BPPS:
            raise CorruptArchiveError(f"CLM: unsupported color depth {bpp} bpp")
        expected_size = width * height * (bpp // 8)
        if unpacked_size <= 0 or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(f"CLM: invalid unpacked size {unpacked_size}")
        if unpacked_size < expected_size:
            raise CorruptArchiveError(
                f"CLM: unpacked size {unpacked_size} < expected pixel buffer {expected_size}"
            )
        return _ClmHeader(
            width=width,
            height=height,
            bpp=bpp,
            data_offset=data_offset,
            unpacked_size=unpacked_size,
        )

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse and validate the 64-byte CLM image header."""
        hdr = self._parse_header(reader)
        return ImageMeta(
            width=hdr.width,
            height=hdr.height,
            bpp=hdr.bpp,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decompress and decode a CLM image into a top-down DecodedImage."""
        hdr = self._parse_header(reader)
        reader.seek(hdr.data_offset)

        palette_bgra: bytes | None = None
        if hdr.bpp == 8:
            remaining = reader.remaining()
            if remaining >= 0 and remaining < _PALETTE_BYTES:
                raise CorruptArchiveError(
                    f"CLM: truncated 8-bit palette ({remaining} < {_PALETTE_BYTES} bytes)"
                )
            palette_bgra = reader.read(_PALETTE_BYTES)

        packed_len = reader.remaining()
        if packed_len == 0:
            raise CorruptArchiveError("CLM: missing compressed pixel payload")
        packed = reader.read(packed_len) if packed_len > 0 else reader._stream.read()

        unpacked = _decompress_mrg_lzss(packed, hdr.unpacked_size)
        expected_size = hdr.width * hdr.height * (hdr.bpp // 8)
        if len(unpacked) < expected_size:
            raise CorruptArchiveError(
                f"CLM: decompressed pixel buffer too short "
                f"({len(unpacked)} < {expected_size} bytes)"
            )
        raw = unpacked[:expected_size]

        if hdr.bpp == 8:
            assert palette_bgra is not None
            pixels = apply_palette_indexed(
                raw,
                palette_bgra,
                width=hdr.width,
                height=hdr.height,
                has_alpha=False,
            )
            mode = "RGB"
        elif hdr.bpp == 24:
            pixels = bgr_to_rgb(raw)
            mode = "RGB"
        else:  # 32 bpp (Bgr32 — 4th byte ignored)
            pixels = bgra_to_rgba(raw, force_opaque=True)
            mode = "RGBA"

        return DecodedImage(
            width=hdr.width,
            height=hdr.height,
            mode=mode,
            pixels=pixels,
        )
