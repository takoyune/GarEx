"""Native pure-Python decoder for Silky's GRD compressed bitmap format.

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Silky/ImageGRD.cs
"""

from __future__ import annotations

import struct
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    apply_palette_indexed,
    bgr555_to_rgb,
    bgr_to_rgb,
    bgra_to_rgba,
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_SIGNATURE = b"CMP_"
_HEADER_SIZE = 12
_LZSS_FRAME_FILL = 0x20
_BMP_FILE_HEADER_SIZE = 14
_BMP_META_PROBE_SIZE = 54


def _parse_bmp_header(bmp: bytes) -> tuple[int, int, int, int, int, bool, int, int]:
    """Parse a BMP header and return (width, height, bpp, data_offset, header_size, top_down, compression, clr_used)."""
    if len(bmp) < _BMP_FILE_HEADER_SIZE + 12:
        raise CorruptArchiveError(f"GRD: decompressed BMP header too short ({len(bmp)} bytes)")
    if bmp[0:2] != b"BM":
        raise CorruptArchiveError("GRD: decompressed stream does not start with 'BM' signature")

    _bf_size, _reserved, data_offset, header_size = struct.unpack_from("<IIII", bmp, 2)

    if header_size == 12:
        width, height, _planes, bpp = struct.unpack_from("<HHHH", bmp, _BMP_FILE_HEADER_SIZE + 4)
        top_down = False
        compression = 0
        clr_used = 0
    elif header_size >= 40:
        if len(bmp) < _BMP_FILE_HEADER_SIZE + 16:
            raise CorruptArchiveError("GRD: truncated BITMAPINFOHEADER")
        raw_width, raw_height, _planes, bpp = struct.unpack_from(
            "<iiHH", bmp, _BMP_FILE_HEADER_SIZE + 4
        )
        if raw_width <= 0 or raw_height == 0:
            raise CorruptArchiveError(
                f"GRD: invalid BMP dimensions {raw_width}x{raw_height}"
            )
        width = raw_width
        top_down = raw_height < 0
        height = -raw_height if top_down else raw_height
        compression = 0
        clr_used = 0
        if len(bmp) >= _BMP_FILE_HEADER_SIZE + 40:
            compression = struct.unpack_from("<I", bmp, _BMP_FILE_HEADER_SIZE + 16)[0]
            clr_used = struct.unpack_from("<I", bmp, _BMP_FILE_HEADER_SIZE + 32)[0]
    else:
        raise CorruptArchiveError(f"GRD: unsupported BMP DIB header size {header_size}")

    validate_image_dimensions(width, height, fmt="GRD")
    return width, height, bpp, data_offset, header_size, top_down, compression, clr_used


def _decode_bmp(bmp: bytes) -> DecodedImage:
    """Decode an uncompressed Windows BMP buffer into a top-down DecodedImage."""
    width, height, bpp, data_offset, header_size, top_down, compression, clr_used = (
        _parse_bmp_header(bmp)
    )
    if compression != 0:
        raise CorruptArchiveError(f"GRD: unsupported BMP compression type {compression}")
    if bpp not in (1, 4, 8, 16, 24, 32):
        raise CorruptArchiveError(f"GRD: unsupported BMP bit depth {bpp}")

    palette_offset = _BMP_FILE_HEADER_SIZE + header_size
    if data_offset < palette_offset:
        raise CorruptArchiveError(
            f"GRD: BMP pixel offset {data_offset} precedes header end {palette_offset}"
        )

    stride = ((width * bpp + 31) // 32) * 4
    pixel_data_size = stride * height
    if data_offset + pixel_data_size > len(bmp):
        raise CorruptArchiveError(
            f"GRD: BMP pixel data truncated (need {data_offset + pixel_data_size} bytes, got {len(bmp)})"
        )

    raw_rows = bmp[data_offset : data_offset + pixel_data_size]

    if bpp == 32:
        row_bytes = width * 4
        if stride == row_bytes:
            packed = raw_rows
        else:
            packed = b"".join(raw_rows[y * stride : y * stride + row_bytes] for y in range(height))
        if not top_down:
            packed = flip_rows(packed, width, height, 4)
        has_alpha = any(packed[i] != 0 for i in range(3, len(packed), 4))
        rgba = bgra_to_rgba(packed, force_opaque=not has_alpha)
        return DecodedImage(width=width, height=height, mode="RGBA", pixels=rgba)

    if bpp == 24:
        row_bytes = width * 3
        if stride == row_bytes:
            packed = raw_rows
        else:
            packed = b"".join(raw_rows[y * stride : y * stride + row_bytes] for y in range(height))
        if not top_down:
            packed = flip_rows(packed, width, height, 3)
        rgb = bgr_to_rgb(packed)
        return DecodedImage(width=width, height=height, mode="RGB", pixels=rgb)

    if bpp == 16:
        row_bytes = width * 2
        if stride == row_bytes:
            packed = raw_rows
        else:
            packed = b"".join(raw_rows[y * stride : y * stride + row_bytes] for y in range(height))
        if not top_down:
            packed = flip_rows(packed, width, height, 2)
        rgb = bgr555_to_rgb(packed)
        return DecodedImage(width=width, height=height, mode="RGB", pixels=rgb)

    # Indexed BMP (1, 4, or 8 bpp)
    entry_size = 3 if header_size == 12 else 4
    max_colors = 1 << bpp
    count = clr_used if 0 < clr_used <= max_colors else max_colors
    palette_end = palette_offset + count * entry_size
    if palette_end > data_offset or palette_end > len(bmp):
        raise CorruptArchiveError("GRD: BMP palette truncated or overlaps pixel data")

    if entry_size == 3:
        palette_bgra = bytearray(count * 4)
        for i in range(count):
            src = palette_offset + i * 3
            dst = i * 4
            palette_bgra[dst : dst + 3] = bmp[src : src + 3]
            palette_bgra[dst + 3] = 0xFF
        palette_bytes = bytes(palette_bgra)
    else:
        palette_bytes = bmp[palette_offset:palette_end]

    if bpp == 8:
        indices = raw_rows
        idx_stride = stride
    else:
        mask = (1 << bpp) - 1
        per_byte = 8 // bpp
        unpacked = bytearray(width * height)
        for y in range(height):
            row_base = y * stride
            dst_base = y * width
            for x in range(width):
                byte_val = raw_rows[row_base + (x // per_byte)]
                shift = 8 - bpp * ((x % per_byte) + 1)
                unpacked[dst_base + x] = (byte_val >> shift) & mask
        indices = bytes(unpacked)
        idx_stride = width

    rgb = apply_palette_indexed(
        indices, palette_bytes, width=width, height=height, stride=idx_stride, has_alpha=False
    )
    if not top_down:
        rgb = flip_rows(rgb, width, height, 3)
    return DecodedImage(width=width, height=height, mode="RGB", pixels=rgb)


@register_image_decoder
class SilkyGrdDecoder(NativeImageDecoder):
    """Decoder for Silky's GRD compressed bitmap image format."""

    tag: ClassVar[str] = "GRD"
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = "Silky's compressed bitmap format"
    extensions: ClassVar[tuple[str, ...]] = (".grd",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        return reader.read(4) == _SIGNATURE

    def _decompress(self, reader: BinaryReader, uncompressed_size: int | None = None) -> bytes:
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            raise CorruptArchiveError(f"GRD: header truncated ({reader.length} bytes)")
        reader.seek(0)
        if reader.read(4) != _SIGNATURE:
            raise CorruptArchiveError("GRD: invalid signature (expected 'CMP_')")
        reader.seek(_HEADER_SIZE)
        remaining = reader.remaining()
        if remaining == 0:
            raise CorruptArchiveError("GRD: empty compressed payload")
        payload = reader.read(remaining) if remaining > 0 else reader._stream.read()
        return decompress_lzss(
            payload,
            uncompressed_size=uncompressed_size,
            frame_fill=_LZSS_FRAME_FILL,
        )

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        header_bytes = self._decompress(reader, uncompressed_size=_BMP_META_PROBE_SIZE)
        width, height, bpp, _offset, _hsize, _top_down, _comp, _clr = _parse_bmp_header(
            header_bytes
        )
        return ImageMeta(width=width, height=height, bpp=bpp, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        bmp_bytes = self._decompress(reader)
        return _decode_bmp(bmp_bytes)
