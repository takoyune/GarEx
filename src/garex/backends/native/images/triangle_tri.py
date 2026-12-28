"""Pure-Python decoder for Triangle TRI images."""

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
from garex.errors import CorruptArchiveError

_TRI_SIGNATURE = b"TRIz"  # 0x7A495254 LE
_TRI_HEADER_SIZE = 8
_TRI_SIZE_XOR = 0x65641538
_TRI_META_UNPACK_SIZE = 56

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


def _unpack_tri(reader: BinaryReader, output_len: int, fmt: str) -> bytes:
    """Decompress a Triangle TRI LZ/XOR stream starting at the current reader position."""
    output = bytearray(output_len)
    dst = 0
    key = 0x7F
    prev_key = 0
    ctl = 0

    while dst < output_len:
        bit = ctl & 0x80000000
        ctl = (ctl << 1) & 0xFFFFFFFF
        if ctl == 0:
            raw_ctl = reader.read(4)
            if len(raw_ctl) < 4:
                raise CorruptArchiveError(f"{fmt}: truncated control word")
            ctl = struct.unpack_from("<I", raw_ctl, 0)[0]
            bit = ctl & 0x80000000
            ctl = (ctl << 1) & 0xFFFFFFFF

        if bit == 0:
            raw_lit = reader.read(1)
            if not raw_lit:
                raise CorruptArchiveError(f"{fmt}: truncated literal byte")
            prev_key = key
            key ^= raw_lit[0]
            output[dst] = key
            dst += 1
        else:
            raw_off = reader.read(2)
            if len(raw_off) < 2:
                raise CorruptArchiveError(f"{fmt}: truncated LZ offset")
            offset = (struct.unpack_from("<H", raw_off, 0)[0] + ctl) & 0xFFFFFFFF
            count = (offset >> 12) & 0xF
            if count == 0:
                raw_cnt = reader.read(1)
                if not raw_cnt:
                    raise CorruptArchiveError(f"{fmt}: truncated LZ count")
                count = (prev_key + raw_cnt[0]) & 0xFF
                if count == 0:
                    break
                count += 15
            count = min(count + 2, output_len - dst)
            src = dst + ~(offset & 0xFFF)
            if src < 0 or src >= dst:
                raise CorruptArchiveError(
                    f"{fmt}: invalid LZ back-reference src={src} at dst={dst}"
                )
            for _ in range(count):
                output[dst] = output[src]
                dst += 1
                src += 1

    return bytes(output[:dst])


def _parse_bmp_info(bmp: bytes, total_size: int, fmt: str) -> _BmpInfo:
    """Parse and validate a Windows/OS2 BMP header inside an unpacked TRI stream."""
    if len(bmp) < _MIN_BMP_SIZE:
        raise CorruptArchiveError(
            f"{fmt}: unpacked BMP too short ({len(bmp)} bytes, need at least {_MIN_BMP_SIZE})"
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

    row_stride = ((width * bpp + 31) // 32) * 4
    required_pixels = row_stride * height
    if pixel_offset < header_end or pixel_offset + required_pixels > total_size:
        raise CorruptArchiveError(
            f"{fmt}: BMP pixel data out of bounds "
            f"(offset={pixel_offset}, size={required_pixels}, total={total_size})"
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
    raw: bytes,
    width: int,
    height: int,
    row_stride: int,
    bytes_per_pixel: int,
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
    if info.bitfields_offset is not None and info.bitfields_offset + 12 > len(bmp):
        raise CorruptArchiveError(f"{fmt}: truncated BMP bitfield masks")

    raw_end = info.pixel_offset + info.row_stride * info.height
    if raw_end > len(bmp):
        raise CorruptArchiveError(
            f"{fmt}: unpacked BMP truncated ({len(bmp)} < {raw_end})"
        )
    raw = bmp[info.pixel_offset : raw_end]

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
class TriangleTriDecoder(NativeImageDecoder):
    """Decoder for Triangle TRI (LZ/XOR-compressed BMP) images."""

    tag: ClassVar[str] = "TRI"
    description: ClassVar[str] = "Triangle image format"
    extensions: ClassVar[tuple[str, ...]] = ("tri",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        """Return True if the stream begins with the TRIz signature and an 8-byte header."""
        if reader.length >= 0 and reader.length < _TRI_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_TRI_HEADER_SIZE)
        return len(header) >= _TRI_HEADER_SIZE and header[:4] == _TRI_SIGNATURE

    def _read_header(self, reader: BinaryReader) -> int:
        """Validate the 8-byte TRI header and return the expected unpacked BMP size."""
        reader.seek(0)
        header = reader.read(_TRI_HEADER_SIZE)
        if len(header) < _TRI_HEADER_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: truncated header ({len(header)} bytes, need {_TRI_HEADER_SIZE})"
            )
        if header[:4] != _TRI_SIGNATURE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid signature {header[:4]!r}, expected {_TRI_SIGNATURE!r}"
            )
        unpacked_size = struct.unpack_from("<I", header, 4)[0] ^ _TRI_SIZE_XOR
        if unpacked_size < _MIN_BMP_SIZE or unpacked_size > DEFAULT_MAX_DECOMPRESS_SIZE:
            raise CorruptArchiveError(
                f"{self.tag}: invalid unpacked BMP size {unpacked_size}"
            )
        return unpacked_size

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        """Unpack the BMP header prefix and return image metadata without full decode."""
        unpacked_size = self._read_header(reader)
        bmp_header = _unpack_tri(reader, min(unpacked_size, _TRI_META_UNPACK_SIZE), self.tag)
        info = _parse_bmp_info(bmp_header, unpacked_size, self.tag)
        return ImageMeta(
            width=info.width,
            height=info.height,
            bpp=info.bpp,
            format=self.tag,
        )

    def decode(self, reader: BinaryReader) -> DecodedImage:
        """Unpack and decode the embedded BMP into a top-down DecodedImage."""
        unpacked_size = self._read_header(reader)
        bmp = _unpack_tri(reader, unpacked_size, self.tag)
        info = _parse_bmp_info(bmp, unpacked_size, self.tag)
        return _decode_bmp_pixels(bmp, info, self.tag)
