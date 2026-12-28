"""Pure-Python decoder for BM_ (SZDD LZSS-compressed BMP) images.

Reference:
- https://github.com/morkt/GARbro/blob/master/ArcFormats/ImageLZ.cs
"""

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
    bgr555_to_rgb,
    bgr565_to_rgb,
    bgr_to_rgb,
    bgra_to_rgba,
    flip_rows,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.lzss import decompress_lzss
from garex.errors import CorruptArchiveError

_SZDD_SIGNATURE = b"SZDD"
_SZDD_DATA_OFFSET = 0x0E

_LZSS_FRAME_SIZE = 0x1000
_LZSS_FRAME_FILL = 0x20
_LZSS_FRAME_INIT_POS = _LZSS_FRAME_SIZE - 0x10

_BMP_SIGNATURE = b"BM"
_BMP_FILE_HEADER_SIZE = 14
_BMP_CORE_HEADER_SIZE = 12
_BMP_INFO_HEADER_SIZE = 40
_MIN_BMP_SIZE = _BMP_FILE_HEADER_SIZE + _BMP_CORE_HEADER_SIZE

_BI_RGB = 0
_BI_BITFIELDS = 3
_SUPPORTED_BPPS = (1, 4, 8, 16, 24, 32)


@dataclass(frozen=True)
class _BmpInfo:
    width: int
    height: int
    bpp: int
    compression: int
    pixel_offset: int
    dib_size: int
    top_down: bool
    colors_used: int
    row_stride: int
    palette_offset: int
    palette_entry_size: int
    bitfields_offset: int | None


def _parse_bmp_info(bmp: bytes, fmt: str) -> _BmpInfo:
    """Parse and validate a Windows/OS2 BMP header inside a decompressed BM_ payload."""
    if len(bmp) < _MIN_BMP_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: decompressed BMP too short ({len(bmp)} bytes, need at least {_MIN_BMP_SIZE})"
        )
    if bmp[:2] != _BMP_SIGNATURE:
        raise CorruptArchiveError(
            f"{fmt}: invalid embedded BMP signature {bmp[:2]!r}, expected {_BMP_SIGNATURE!r}"
        )

    pixel_offset = struct.unpack_from("<I", bmp, 10)[0]
    dib_size = struct.unpack_from("<I", bmp, _BMP_FILE_HEADER_SIZE)[0]
    if dib_size != _BMP_CORE_HEADER_SIZE and dib_size < _BMP_INFO_HEADER_SIZE:
        raise CorruptArchiveError(f"{fmt}: unsupported BMP DIB header size {dib_size}")

    header_end = _BMP_FILE_HEADER_SIZE + dib_size
    if len(bmp) < header_end:
        raise CorruptArchiveError(
            f"{fmt}: truncated BMP DIB header ({len(bmp)} < {header_end})"
        )

    if dib_size == _BMP_CORE_HEADER_SIZE:
        raw_w, raw_h, _planes, bpp = struct.unpack_from("<HHHH", bmp, _BMP_FILE_HEADER_SIZE + 4)
        width = raw_w
        height = raw_h
        top_down = False
        compression = _BI_RGB
        colors_used = 0
        palette_entry_size = 3
        palette_offset = header_end
        bitfields_offset = None
    else:
        width, raw_h, _planes, bpp, compression = struct.unpack_from(
            "<iiHHI", bmp, _BMP_FILE_HEADER_SIZE + 4
        )
        colors_used = struct.unpack_from("<I", bmp, _BMP_FILE_HEADER_SIZE + 32)[0]
        top_down = raw_h < 0
        height = abs(raw_h)
        palette_entry_size = 4
        if compression == _BI_BITFIELDS and dib_size == _BMP_INFO_HEADER_SIZE:
            bitfields_offset = header_end
            palette_offset = header_end + 12
        elif compression == _BI_BITFIELDS and dib_size >= 52:
            bitfields_offset = _BMP_FILE_HEADER_SIZE + _BMP_INFO_HEADER_SIZE
            palette_offset = header_end
        else:
            bitfields_offset = None
            palette_offset = header_end

    validate_image_dimensions(width, height, fmt=fmt)

    if bpp not in _SUPPORTED_BPPS:
        raise CorruptArchiveError(f"{fmt}: unsupported BMP bit depth {bpp}")

    if compression == _BI_BITFIELDS:
        if bpp not in (16, 32):
            raise CorruptArchiveError(
                f"{fmt}: BI_BITFIELDS compression unsupported for {bpp}-bpp BMP"
            )
    elif compression != _BI_RGB:
        raise CorruptArchiveError(f"{fmt}: unsupported BMP compression {compression}")

    if bitfields_offset is not None and bitfields_offset + 12 > len(bmp):
        raise CorruptArchiveError(f"{fmt}: truncated BMP bitfield masks")

    row_stride = ((width * bpp + 31) // 32) * 4
    required_pixels = row_stride * height
    if pixel_offset < header_end or pixel_offset + required_pixels > len(bmp):
        raise CorruptArchiveError(
            f"{fmt}: BMP pixel data out of bounds "
            f"(offset={pixel_offset}, size={required_pixels}, total={len(bmp)})"
        )

    return _BmpInfo(
        width=width,
        height=height,
        bpp=bpp,
        compression=compression,
        pixel_offset=pixel_offset,
        dib_size=dib_size,
        top_down=top_down,
        colors_used=colors_used,
        row_stride=row_stride,
        palette_offset=palette_offset,
        palette_entry_size=palette_entry_size,
        bitfields_offset=bitfields_offset,
    )


def _read_palette_bgra(bmp: bytes, info: _BmpInfo, fmt: str) -> bytes:
    """Read BMP color table and normalize entries to 4-byte BGRA tuples."""
    max_entries = 1 << info.bpp
    count = info.colors_used if 0 < info.colors_used <= max_entries else max_entries
    table_bytes = count * info.palette_entry_size
    if info.palette_offset + table_bytes > info.pixel_offset:
        raise CorruptArchiveError(
            f"{fmt}: BMP palette ({count} entries) overflows pixel offset {info.pixel_offset}"
        )

    out = bytearray(count * 4)
    src = info.palette_offset
    dst = 0
    for _ in range(count):
        out[dst] = bmp[src]
        out[dst + 1] = bmp[src + 1]
        out[dst + 2] = bmp[src + 2]
        out[dst + 3] = 0xFF
        src += info.palette_entry_size
        dst += 4
    return bytes(out)


def _unpack_low_bpp_indices(raw: bytes, info: _BmpInfo) -> bytes:
    """Unpack 1-bit or 4-bit row-aligned BMP indices to 1-byte-per-pixel rows."""
    width = info.width
    height = info.height
    out = bytearray(width * height)
    if info.bpp == 4:
        for y in range(height):
            row_start = y * info.row_stride
            dst = y * width
            for x in range(width):
                byte = raw[row_start + (x >> 1)]
                out[dst + x] = (byte >> 4) if (x & 1) == 0 else (byte & 0x0F)
    else:  # bpp == 1
        for y in range(height):
            row_start = y * info.row_stride
            dst = y * width
            for x in range(width):
                byte = raw[row_start + (x >> 3)]
                out[dst + x] = (byte >> (7 - (x & 7))) & 1
    return bytes(out)


def _strip_row_padding(
    raw: bytes, width: int, height: int, row_stride: int, bytes_per_pixel: int
) -> bytes:
    """Copy pixel rows from a 4-byte-aligned BMP buffer into tightly packed bytes."""
    tight_stride = width * bytes_per_pixel
    if row_stride == tight_stride:
        return raw[: tight_stride * height]
    out = bytearray(tight_stride * height)
    for y in range(height):
        src = y * row_stride
        dst = y * tight_stride
        out[dst : dst + tight_stride] = raw[src : src + tight_stride]
    return bytes(out)


def _decode_bmp_pixels(bmp: bytes, info: _BmpInfo, fmt: str) -> DecodedImage:
    """Decode validated BMP payload into a top-down DecodedImage."""
    raw = bmp[info.pixel_offset : info.pixel_offset + info.row_stride * info.height]

    if info.bpp in (1, 4, 8):
        palette_bgra = _read_palette_bgra(bmp, info, fmt)
        if info.bpp == 8:
            indices = raw
            stride = info.row_stride
        else:
            indices = _unpack_low_bpp_indices(raw, info)
            stride = info.width
        pixels = apply_palette_indexed(
            indices,
            palette_bgra,
            width=info.width,
            height=info.height,
            stride=stride,
            has_alpha=False,
        )
        mode = "RGB"
        channels = 3
    elif info.bpp == 16:
        packed = _strip_row_padding(raw, info.width, info.height, info.row_stride, 2)
        use_565 = False
        if info.bitfields_offset is not None:
            _r_mask, g_mask, _b_mask = struct.unpack_from("<III", bmp, info.bitfields_offset)
            use_565 = g_mask == 0x07E0
        pixels = bgr565_to_rgb(packed) if use_565 else bgr555_to_rgb(packed)
        mode = "RGB"
        channels = 3
    elif info.bpp == 24:
        packed = _strip_row_padding(raw, info.width, info.height, info.row_stride, 3)
        pixels = bgr_to_rgb(packed)
        mode = "RGB"
        channels = 3
    else:  # 32 bpp
        packed = _strip_row_padding(raw, info.width, info.height, info.row_stride, 4)
        has_alpha = any(packed[i] != 0 for i in range(3, len(packed), 4))
        pixels = bgra_to_rgba(packed, force_opaque=not has_alpha)
        mode = "RGBA"
        channels = 4

    if not info.top_down:
        pixels = flip_rows(pixels, info.width, info.height, channels)

    return DecodedImage(
        width=info.width,
        height=info.height,
        mode=mode,
        pixels=pixels,
    )


@register_image_decoder
class BmLzDecoder(NativeImageDecoder):
    """Decoder for BM_ (SZDD LZSS-compressed BMP) images."""

    tag: ClassVar[str] = "BM_"
    description: ClassVar[str] = "LZ-compressed bitmap"
    extensions: ClassVar[tuple[str, ...]] = ("bm_", "gpp", "meh", "gr_")
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the SZDD signature and 14-byte header."""
        if reader.length >= 0 and reader.length < _SZDD_DATA_OFFSET:
            return False
        reader.seek(0)
        header = reader.peek(_SZDD_DATA_OFFSET)
        return len(header) >= _SZDD_DATA_OFFSET and header[:4] == _SZDD_SIGNATURE

    def _decompress_bmp(self, reader: BinaryReader) -> bytes:
        """Validate the SZDD header and LZSS-decompress the embedded BMP stream."""
        reader.seek(0)
        header = reader.read(_SZDD_DATA_OFFSET)
        if header[:4] != _SZDD_SIGNATURE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid signature {header[:4]!r}, expected {_SZDD_SIGNATURE!r}"
            )
        remaining = reader.remaining()
        if remaining == 0:
            raise CorruptArchiveError(f"{self.tag}: missing LZSS-compressed BMP payload")
        compressed = reader.read(remaining) if remaining > 0 else reader._stream.read()
        if not compressed:
            raise CorruptArchiveError(f"{self.tag}: missing LZSS-compressed BMP payload")
        return decompress_lzss(
            compressed,
            None,
            frame_size=_LZSS_FRAME_SIZE,
            frame_init_pos=_LZSS_FRAME_INIT_POS,
            frame_fill=_LZSS_FRAME_FILL,
            max_size=DEFAULT_MAX_DECOMPRESS_SIZE,
        )

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Decompress and parse BMP metadata without decoding pixels."""
        bmp = self._decompress_bmp(reader)
        info = _parse_bmp_info(bmp, self.tag)
        return ImageMeta(
            width=info.width,
            height=info.height,
            bpp=info.bpp,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Decompress and decode the embedded BMP into a top-down DecodedImage."""
        bmp = self._decompress_bmp(reader)
        info = _parse_bmp_info(bmp, self.tag)
        return _decode_bmp_pixels(bmp, info, self.tag)
