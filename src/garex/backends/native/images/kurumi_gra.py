"""Native decoder for Kurumi Virgin Snow GRA/VS images.

Reference:
    https://github.com/morkt/GARbro/blob/master/ArcFormats/Kurumi/ImageGRA.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader, safe_zlib_decompress
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    apply_palette_indexed,
    bgr555_to_rgb,
    bgr_to_rgb,
    bgra_to_rgba,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

_GRA_SIGNATURE = b"Virgin Snow Compressed Data 1.0"
_HEADER_SIZE = 0x20
_XOR_KEY = (0x5A, 0xA5)
_BMP_MAGIC = b"BM"
_BMP_FILE_HEADER_SIZE = 14
_CORE_HEADER_SIZE = 12
_INFO_HEADER_MIN_SIZE = 40
_BI_RGB = 0


def _decrypt_payload(encrypted: bytes) -> bytes:
    """Decrypt payload using the alternating 2-byte XOR key (0x5A, 0xA5)."""
    out = bytearray(encrypted)
    k0, k1 = _XOR_KEY
    for i in range(0, len(out), 2):
        out[i] ^= k0
    for i in range(1, len(out), 2):
        out[i] ^= k1
    return bytes(out)


def _unpack_bmp(reader: BinaryReader) -> bytes:
    """Validate the GRA/VS header, decrypt, and zlib-decompress the embedded BMP."""
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"GRA/VS: stream too short ({reader.length} < {_HEADER_SIZE} bytes)"
        )
    reader.seek(0)
    header = reader.read_exact(_HEADER_SIZE)
    if header[: len(_GRA_SIGNATURE)] != _GRA_SIGNATURE:
        raise CorruptArchiveError(
            f"GRA/VS: invalid signature {header[: len(_GRA_SIGNATURE)]!r}"
        )
    remaining = reader.remaining()
    if remaining == 0:
        raise CorruptArchiveError("GRA/VS: missing compressed payload")
    encrypted = reader.read_exact(remaining) if remaining > 0 else reader._stream.read()
    decrypted = _decrypt_payload(encrypted)
    return safe_zlib_decompress(decrypted)


def _parse_bmp_header(
    bmp: bytes,
) -> tuple[int, int, int, bool, int, int, int, int]:
    """Parse and validate BMP headers.

    Returns:
        (width, height, bpp, top_down, pixel_offset, dib_size, compression, colors_used)
    """
    if len(bmp) < _BMP_FILE_HEADER_SIZE + 4:
        raise CorruptArchiveError(
            f"GRA/VS: decompressed BMP too short ({len(bmp)} bytes)"
        )
    if bmp[:2] != _BMP_MAGIC:
        raise CorruptArchiveError(
            f"GRA/VS: invalid embedded BMP signature {bmp[:2]!r}"
        )
    _, _, _, pixel_offset = struct.unpack_from("<IHH I", bmp, 2)
    dib_size = struct.unpack_from("<I", bmp, _BMP_FILE_HEADER_SIZE)[0]

    if dib_size == _CORE_HEADER_SIZE:
        if len(bmp) < _BMP_FILE_HEADER_SIZE + _CORE_HEADER_SIZE:
            raise CorruptArchiveError("GRA/VS: truncated BITMAPCOREHEADER")
        width, height, _, bpp = struct.unpack_from(
            "<HHHH", bmp, _BMP_FILE_HEADER_SIZE + 4
        )
        top_down = False
        compression = _BI_RGB
        colors_used = 0
    elif dib_size >= _INFO_HEADER_MIN_SIZE:
        if len(bmp) < _BMP_FILE_HEADER_SIZE + dib_size:
            raise CorruptArchiveError("GRA/VS: truncated BITMAPINFOHEADER")
        width, raw_height, _, bpp, compression = struct.unpack_from(
            "<iiHHI", bmp, _BMP_FILE_HEADER_SIZE + 4
        )
        if raw_height == 0:
            raise CorruptArchiveError("GRA/VS: invalid BMP height 0")
        top_down = raw_height < 0
        height = abs(raw_height)
        colors_used = struct.unpack_from("<I", bmp, _BMP_FILE_HEADER_SIZE + 32)[0]
    else:
        raise CorruptArchiveError(f"GRA/VS: unsupported BMP header size {dib_size}")

    validate_image_dimensions(width, height, fmt="GRA/VS")
    if pixel_offset < _BMP_FILE_HEADER_SIZE + dib_size or pixel_offset > len(bmp):
        raise CorruptArchiveError(
            f"GRA/VS: BMP pixel offset {pixel_offset} out of bounds (size {len(bmp)})"
        )
    return width, height, bpp, top_down, pixel_offset, dib_size, compression, colors_used


def _extract_top_down_rows(
    bmp: bytes,
    pixel_offset: int,
    width: int,
    height: int,
    bytes_per_pixel: int,
    *,
    top_down: bool,
) -> bytes:
    """Extract unpadded top-down pixel rows from a 4-byte-aligned BMP buffer."""
    row_bytes = width * bytes_per_pixel
    stride = (row_bytes + 3) & ~3
    required = pixel_offset + stride * height
    if len(bmp) < required:
        raise CorruptArchiveError(
            f"GRA/VS: truncated BMP pixel data ({len(bmp)} < {required} bytes)"
        )
    out = bytearray(row_bytes * height)
    for y in range(height):
        src_y = y if top_down else height - 1 - y
        src_start = pixel_offset + src_y * stride
        dst_start = y * row_bytes
        out[dst_start : dst_start + row_bytes] = bmp[src_start : src_start + row_bytes]
    return bytes(out)


def _read_bmp_palette_bgra(
    bmp: bytes,
    palette_offset: int,
    pixel_offset: int,
    dib_size: int,
    colors_used: int,
) -> bytes:
    """Read BMP color table and normalize entries to 4-byte BGRA tuples."""
    entry_size = 3 if dib_size == _CORE_HEADER_SIZE else 4
    available = max(0, pixel_offset - palette_offset)
    max_entries = available // entry_size
    if colors_used == 0:
        count = min(256, max_entries)
    else:
        count = colors_used
    if count <= 0:
        raise CorruptArchiveError("GRA/VS: 8-bit BMP palette is empty")
    if palette_offset + count * entry_size > pixel_offset:
        raise CorruptArchiveError("GRA/VS: BMP palette extends past pixel offset")

    if entry_size == 4:
        return bmp[palette_offset : palette_offset + count * 4]

    out = bytearray(count * 4)
    for i in range(count):
        src = palette_offset + i * 3
        dst = i * 4
        out[dst : dst + 3] = bmp[src : src + 3]
        out[dst + 3] = 0xFF
    return bytes(out)


@register_image_decoder
class KurumiGraDecoder(NativeImageDecoder):
    """Decoder for Kurumi Virgin Snow GRA/VS (XOR + zlib BMP) images."""

    tag: ClassVar[str] = "GRA/VS"
    description: ClassVar[str] = "Virgin Snow image format"
    extensions: ClassVar[tuple[str, ...]] = ("gra",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the GRA/VS ASCII header."""
        if reader.length >= 0 and reader.length <= _HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HEADER_SIZE)
        if len(header) != _HEADER_SIZE:
            return False
        return header[: len(_GRA_SIGNATURE)] == _GRA_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Unpack the embedded BMP header and return image metadata."""
        bmp = _unpack_bmp(reader)
        width, height, bpp, _, _, _, _, _ = _parse_bmp_header(bmp)
        return ImageMeta(width=width, height=height, bpp=bpp, format="GRA/VS")

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decrypt, decompress, and decode the embedded BMP into a top-down DecodedImage."""
        bmp = _unpack_bmp(reader)
        (
            width,
            height,
            bpp,
            top_down,
            pixel_offset,
            dib_size,
            compression,
            colors_used,
        ) = _parse_bmp_header(bmp)

        if compression != _BI_RGB:
            raise CorruptArchiveError(
                f"GRA/VS: unsupported BMP compression method {compression}"
            )

        if bpp == 8:
            palette_offset = _BMP_FILE_HEADER_SIZE + dib_size
            palette_bgra = _read_bmp_palette_bgra(
                bmp, palette_offset, pixel_offset, dib_size, colors_used
            )
            indices = _extract_top_down_rows(
                bmp, pixel_offset, width, height, 1, top_down=top_down
            )
            pixels = apply_palette_indexed(
                indices,
                palette_bgra,
                width=width,
                height=height,
                stride=width,
                has_alpha=False,
            )
            mode = "RGB"
        elif bpp == 16:
            raw = _extract_top_down_rows(
                bmp, pixel_offset, width, height, 2, top_down=top_down
            )
            pixels = bgr555_to_rgb(raw)
            mode = "RGB"
        elif bpp == 24:
            raw = _extract_top_down_rows(
                bmp, pixel_offset, width, height, 3, top_down=top_down
            )
            pixels = bgr_to_rgb(raw)
            mode = "RGB"
        elif bpp == 32:
            raw = _extract_top_down_rows(
                bmp, pixel_offset, width, height, 4, top_down=top_down
            )
            pixels = bgra_to_rgba(raw)
            mode = "RGBA"
        else:
            raise CorruptArchiveError(f"GRA/VS: unsupported BMP bit depth {bpp}")

        return DecodedImage(width=width, height=height, mode=mode, pixels=pixels)
