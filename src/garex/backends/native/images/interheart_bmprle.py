"""Pure-Python decoder for Interheart / Candy Soft BMP/RLE (BMP24RLE) images."""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader, DEFAULT_MAX_DECOMPRESS_SIZE
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    bgr_to_rgb,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_BMPRLE_SIGNATURE = b"BMP24RLE"
_BMPRLE_HEADER_SIZE = 0x26
_BMP_FILE_MAGIC = b"BM"
_MIN_BMP_HEADER_SIZE = 26  # BITMAPFILEHEADER (14) + BITMAPCOREHEADER (12)


def _row_stride_24bpp(width: int) -> int:
    """Return 4-byte-aligned row stride in bytes for a 24-bit BMP."""
    return (width * 3 + 3) & ~3


def _decompress_bmprle(
    reader: BinaryReader,
    header_size: int,
    unpacked_size: int,
) -> bytes:
    """Decompress a BMP24RLE stream into a complete Windows BMP byte buffer."""
    output = bytearray(unpacked_size)
    reader.seek(8)
    bmp_header = reader.read(header_size)
    output[:header_size] = bmp_header

    dst = header_size
    remaining_len = reader.length - reader.tell() if reader.length >= 0 else -1
    if remaining_len == 0:
        if dst + 3 <= unpacked_size:
            raise CorruptArchiveError(
                "BMP/RLE: truncated stream before pixel data"
            )
        return bytes(output)

    data = reader.read_remaining() if hasattr(reader, "read_remaining") else reader.read(max(0, remaining_len))
    src = 0
    data_len = len(data)

    def read_triplet() -> bytes:
        nonlocal src
        if src + 3 <= data_len:
            triplet = data[src : src + 3]
            src += 3
            return triplet
        return b""

    def read_u16() -> int:
        nonlocal src
        if src + 2 > data_len:
            raise CorruptArchiveError(
                "BMP/RLE: truncated RLE repeat count"
            )
        (val,) = struct.unpack_from("<H", data, src)
        src += 2
        return val

    buf = read_triplet()
    if len(buf) < 3:
        if dst + 3 <= unpacked_size:
            raise CorruptArchiveError(
                "BMP/RLE: truncated stream before first RGB triplet"
            )
        return bytes(output)

    while dst + 3 <= unpacked_size:
        r, g, b = buf[0], buf[1], buf[2]
        output[dst] = b
        output[dst + 1] = g
        output[dst + 2] = r
        dst += 3

        next_buf = read_triplet()
        if len(next_buf) < 3:
            if dst + 3 <= unpacked_size:
                raise CorruptArchiveError(
                    "BMP/RLE: truncated stream before unpacked BMP is complete"
                )
            break

        if next_buf[0] == r and next_buf[1] == g and next_buf[2] == b:
            if dst + 3 > unpacked_size:
                break
            output[dst] = b
            output[dst + 1] = g
            output[dst + 2] = r
            dst += 3

            count = read_u16()
            if dst + count * 3 > unpacked_size:
                raise CorruptArchiveError(
                    f"BMP/RLE: RLE run of {count} pixels overflows output buffer "
                    f"({dst + count * 3} > {unpacked_size})"
                )
            bgr = bytes((b, g, r))
            if count > 0:
                end = dst + count * 3
                output[dst:end] = bgr * count
                dst = end

            if dst + 3 <= unpacked_size:
                next_buf = read_triplet()
                if len(next_buf) < 3:
                    raise CorruptArchiveError(
                        "BMP/RLE: truncated stream after RLE run"
                    )
        buf = next_buf

    return bytes(output)


def _decode_bmp24_to_rgb(
    bmp: bytes,
    *,
    width: int,
    height: int,
    header_size: int,
    fmt: str,
) -> bytes:
    """Extract top-down RGB24 pixels from a bottom-up 24-bit BMP buffer."""
    stride = _row_stride_24bpp(width)
    pixel_end = header_size + stride * height
    if len(bmp) < pixel_end:
        raise CorruptArchiveError(
            f"{fmt}: decompressed BMP buffer too short ({len(bmp)} < {pixel_end})"
        )
    row_bytes = width * 3
    out = bytearray(row_bytes * height)
    for y in range(height):
        src_y = height - 1 - y
        src_off = header_size + src_y * stride
        dst_off = y * row_bytes
        out[dst_off : dst_off + row_bytes] = bgr_to_rgb(
            bmp[src_off : src_off + row_bytes]
        )
    return bytes(out)


@register_image_decoder
class InterheartBmpRleDecoder(NativeImageDecoder):
    """Decoder for Interheart / Candy Soft BMP/RLE (BMP24RLE) images."""

    tag: ClassVar[str] = "BMP/RLE"
    description: ClassVar[str] = "Candy Soft RLE-compressed bitmap"
    extensions: ClassVar[tuple[str, ...]] = ("bmp",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with a BMP24RLE header."""
        if reader.length >= 0 and reader.length < _BMPRLE_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_BMPRLE_HEADER_SIZE)
        if len(header) < _BMPRLE_HEADER_SIZE:
            return False
        return (
            header[:8] == _BMPRLE_SIGNATURE
            and header[8:10] == _BMP_FILE_MAGIC
        )

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Parse BMP24RLE header metadata and validate bounds and dimensions."""
        reader.seek(0)
        header = reader.read(_BMPRLE_HEADER_SIZE)
        if header[:8] != _BMPRLE_SIGNATURE:
            raise CorruptArchiveError(
                f"BMP/RLE: invalid signature {header[:8]!r}, expected {_BMPRLE_SIGNATURE!r}"
            )
        if header[8:10] != _BMP_FILE_MAGIC:
            raise CorruptArchiveError(
                f"BMP/RLE: invalid embedded BMP magic {header[8:10]!r}, expected {_BMP_FILE_MAGIC!r}"
            )

        (unpacked_size,) = struct.unpack_from("<i", header, 0x0A)
        (header_size,) = struct.unpack_from("<i", header, 0x12)
        (width,) = struct.unpack_from("<I", header, 0x1A)
        (height,) = struct.unpack_from("<I", header, 0x1E)
        (bpp,) = struct.unpack_from("<H", header, 0x24)

        validate_image_dimensions(width, height, fmt=self.tag)
        if bpp != 24:
            raise CorruptArchiveError(
                f"BMP/RLE: unsupported bit depth {bpp}, expected 24"
            )
        if header_size < _MIN_BMP_HEADER_SIZE:
            raise CorruptArchiveError(
                f"BMP/RLE: invalid BMP header_size {header_size} (< {_MIN_BMP_HEADER_SIZE})"
            )
        if unpacked_size <= header_size or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"BMP/RLE: invalid unpacked_size {unpacked_size}"
            )
        expected_size = header_size + _row_stride_24bpp(width) * height
        if unpacked_size < expected_size:
            raise CorruptArchiveError(
                f"BMP/RLE: unpacked_size {unpacked_size} smaller than required {expected_size}"
            )

        return ImageMeta(
            width=width,
            height=height,
            bpp=bpp,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decode BMP24RLE stream into a top-down RGB DecodedImage."""
        meta = self.read_meta(reader)
        reader.seek(0)
        header = reader.read(_BMPRLE_HEADER_SIZE)
        (unpacked_size,) = struct.unpack_from("<i", header, 0x0A)
        (header_size,) = struct.unpack_from("<i", header, 0x12)

        bmp = _decompress_bmprle(reader, header_size, unpacked_size)
        pixels = _decode_bmp24_to_rgb(
            bmp,
            width=meta.width,
            height=meta.height,
            header_size=header_size,
            fmt=self.tag,
        )
        return DecodedImage(
            width=meta.width,
            height=meta.height,
            mode="RGB",
            pixels=pixels,
        )
