"""PSM obfuscated PNG image decoder (Pure Python, stdlib only).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/ImagePSM.cs
- Specification: docs/formats/IMG_PSM.md
"""

from __future__ import annotations

import struct
import zlib
from typing import ClassVar

from garex.backends.native.binary import BinaryReader, safe_zlib_decompress
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.errors import CorruptArchiveError

PSM_SIGNATURE_4 = b"\xedPNG"  # 0x474E50ED little-endian
PNG_REST_SIGNATURE = b"\r\n\x1a\n"
PSM_SIGNATURE = PSM_SIGNATURE_4 + PNG_REST_SIGNATURE
_SIG_LEN = 8
_IHDR_LEN = 13
_MAX_CHUNK_LEN = 256 * 1024 * 1024

_VALID_BIT_DEPTHS: dict[int, frozenset[int]] = {
    0: frozenset({1, 2, 4, 8, 16}),  # Grayscale
    2: frozenset({8, 16}),           # Truecolor RGB
    3: frozenset({1, 2, 4, 8}),      # Indexed palette
    4: frozenset({8, 16}),           # Grayscale + Alpha
    6: frozenset({8, 16}),           # Truecolor RGBA
}

_CHANNELS_BY_COLOR_TYPE: dict[int, int] = {
    0: 1,
    2: 3,
    3: 1,
    4: 2,
    6: 4,
}

# Adam7 pass parameters: (x_start, y_start, x_step, y_step)
_ADAM7_PASSES: tuple[tuple[int, int, int, int], ...] = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _check_psm_signature(reader: BinaryReader) -> None:
    if reader.length >= 0 and reader.length < _SIG_LEN:
        raise CorruptArchiveError(
            f"PSM: stream too short for signature ({reader.length} bytes)"
        )
    reader.seek(0)
    sig = reader.read_exact(_SIG_LEN)
    if sig != PSM_SIGNATURE:
        raise CorruptArchiveError(f"PSM: invalid signature {sig!r}")


def _read_chunk(reader: BinaryReader) -> tuple[bytes, bytes]:
    """Read and CRC-verify a single PNG chunk."""
    length = reader.read_u32_be()
    chunk_type = reader.read_exact(4)
    if length > _MAX_CHUNK_LEN:
        raise CorruptArchiveError(
            f"PSM: chunk {chunk_type!r} length {length} exceeds limit"
        )
    remaining = reader.remaining()
    if remaining >= 0 and length + 4 > remaining:
        raise CorruptArchiveError(
            f"PSM: chunk {chunk_type!r} length {length} exceeds remaining {remaining} bytes"
        )
    data = reader.read_exact(length)
    expected_crc = reader.read_u32_be()
    actual_crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    if actual_crc != expected_crc:
        raise CorruptArchiveError(
            f"PSM: CRC mismatch in chunk {chunk_type!r} "
            f"(got 0x{actual_crc:08X}, expected 0x{expected_crc:08X})"
        )
    return chunk_type, data


def _parse_ihdr(
    reader: BinaryReader,
) -> tuple[int, int, int, int, int, int]:
    """Read and validate the first chunk (IHDR).

    Returns (width, height, bit_depth, color_type, interlace, bpp).
    """
    chunk_type, data = _read_chunk(reader)
    if chunk_type != b"IHDR" or len(data) != _IHDR_LEN:
        raise CorruptArchiveError(
            f"PSM: expected 13-byte IHDR chunk, got {chunk_type!r} ({len(data)} bytes)"
        )
    width, height, bit_depth, color_type, compression, filter_method, interlace = (
        struct.unpack(">IIBBBBB", data)
    )
    validate_image_dimensions(width, height, fmt="PSM")

    valid_depths = _VALID_BIT_DEPTHS.get(color_type)
    if valid_depths is None or bit_depth not in valid_depths:
        raise CorruptArchiveError(
            f"PSM: unsupported color_type={color_type}, bit_depth={bit_depth}"
        )
    if compression != 0:
        raise CorruptArchiveError(f"PSM: unsupported compression method {compression}")
    if filter_method != 0:
        raise CorruptArchiveError(f"PSM: unsupported filter method {filter_method}")
    if interlace not in (0, 1):
        raise CorruptArchiveError(f"PSM: unsupported interlace method {interlace}")

    bpp = bit_depth * _CHANNELS_BY_COLOR_TYPE[color_type]
    return width, height, bit_depth, color_type, interlace, bpp


def _row_bytes(width: int, bits_per_pixel: int) -> int:
    return (width * bits_per_pixel + 7) // 8


def _expected_raw_size(
    width: int, height: int, bits_per_pixel: int, interlace: int
) -> int:
    if interlace == 0:
        return height * (1 + _row_bytes(width, bits_per_pixel))
    total = 0
    for x0, y0, dx, dy in _ADAM7_PASSES:
        if width > x0 and height > y0:
            pw = (width - x0 + dx - 1) // dx
            ph = (height - y0 + dy - 1) // dy
            total += ph * (1 + _row_bytes(pw, bits_per_pixel))
    return total


def _unfilter_pass(
    raw: bytes,
    offset: int,
    width: int,
    height: int,
    bits_per_pixel: int,
) -> tuple[bytes, int]:
    """Unfilter a contiguous block of PNG scanlines."""
    stride = _row_bytes(width, bits_per_pixel)
    bpp_bytes = max(1, (bits_per_pixel + 7) // 8)
    out = bytearray(stride * height)
    prev = bytearray(stride)

    for y in range(height):
        if offset >= len(raw):
            raise CorruptArchiveError("PSM: truncated decompressed scanline data")
        flt = raw[offset]
        offset += 1
        end = offset + stride
        if end > len(raw):
            raise CorruptArchiveError("PSM: truncated scanline row")
        row = bytearray(raw[offset:end])
        offset = end

        if flt == 0:
            pass
        elif flt == 1:  # Sub
            for i in range(bpp_bytes, stride):
                row[i] = (row[i] + row[i - bpp_bytes]) & 0xFF
        elif flt == 2:  # Up
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif flt == 3:  # Average
            for i in range(stride):
                a = row[i - bpp_bytes] if i >= bpp_bytes else 0
                b = prev[i]
                row[i] = (row[i] + ((a + b) >> 1)) & 0xFF
        elif flt == 4:  # Paeth
            for i in range(stride):
                a = row[i - bpp_bytes] if i >= bpp_bytes else 0
                b = prev[i]
                c = prev[i - bpp_bytes] if i >= bpp_bytes else 0
                row[i] = (row[i] + _paeth_predictor(a, b, c)) & 0xFF
        else:
            raise CorruptArchiveError(f"PSM: invalid PNG filter type {flt}")

        dst = y * stride
        out[dst : dst + stride] = row
        prev = row

    return bytes(out), offset


def _extract_subbyte_samples(row: bytes, width: int, bit_depth: int) -> list[int]:
    """Extract width samples of bit_depth in (1, 2, 4, 8) from a packed row."""
    if bit_depth == 8:
        return list(row[:width])
    mask = (1 << bit_depth) - 1
    samples: list[int] = []
    shift_start = 8 - bit_depth
    for x in range(width):
        bit_pos = x * bit_depth
        byte_idx = bit_pos >> 3
        shift = shift_start - (bit_pos & 7)
        samples.append((row[byte_idx] >> shift) & mask)
    return samples


def _decode_rows_to_pixels(
    scanlines: bytes,
    width: int,
    height: int,
    bit_depth: int,
    color_type: int,
    plte: bytes | None,
    trns: bytes | None,
) -> tuple[str, bytes]:
    """Convert un-interlaced unfiltered scanlines into (mode, pixels)."""
    channels = _CHANNELS_BY_COLOR_TYPE[color_type]
    bits_per_pixel = bit_depth * channels
    stride = _row_bytes(width, bits_per_pixel)

    if color_type == 0:
        return _convert_grayscale(scanlines, width, height, stride, bit_depth, trns)
    if color_type == 2:
        return _convert_rgb(scanlines, width, height, stride, bit_depth, trns)
    if color_type == 3:
        if plte is None:
            raise CorruptArchiveError("PSM: indexed PNG missing PLTE chunk")
        return _convert_palette(scanlines, width, height, stride, bit_depth, plte, trns)
    if color_type == 4:
        return _convert_gray_alpha(scanlines, width, height, stride, bit_depth)
    if color_type == 6:
        return _convert_rgba(scanlines, width, height, stride, bit_depth)
    raise CorruptArchiveError(f"PSM: unsupported color_type={color_type}")


def _convert_grayscale(
    scanlines: bytes,
    width: int,
    height: int,
    stride: int,
    bit_depth: int,
    trns: bytes | None,
) -> tuple[str, bytes]:
    has_trns = trns is not None and len(trns) >= 2
    trns_val = struct.unpack(">H", trns[:2])[0] if has_trns else -1
    max_val = (1 << bit_depth) - 1

    if not has_trns:
        out = bytearray(width * height)
        for y in range(height):
            row = scanlines[y * stride : (y + 1) * stride]
            dst = y * width
            if bit_depth == 8:
                out[dst : dst + width] = row[:width]
            elif bit_depth == 16:
                for x in range(width):
                    out[dst + x] = row[x * 2]
            else:
                samples = _extract_subbyte_samples(row, width, bit_depth)
                for x, v in enumerate(samples):
                    out[dst + x] = (v * 255) // max_val
        return "L", bytes(out)

    out = bytearray(width * height * 4)
    for y in range(height):
        row = scanlines[y * stride : (y + 1) * stride]
        dst = y * width * 4
        if bit_depth == 16:
            for x in range(width):
                raw_v = struct.unpack_from(">H", row, x * 2)[0]
                g = raw_v >> 8
                out[dst : dst + 4] = bytes((g, g, g, 0 if raw_v == trns_val else 255))
                dst += 4
        else:
            samples = _extract_subbyte_samples(row, width, bit_depth)
            for v in samples:
                g = v if bit_depth == 8 else (v * 255) // max_val
                out[dst : dst + 4] = bytes((g, g, g, 0 if v == trns_val else 255))
                dst += 4
    return "RGBA", bytes(out)


def _convert_rgb(
    scanlines: bytes,
    width: int,
    height: int,
    stride: int,
    bit_depth: int,
    trns: bytes | None,
) -> tuple[str, bytes]:
    has_trns = trns is not None and len(trns) >= 6
    trns_rgb = struct.unpack(">HHH", trns[:6]) if has_trns else (-1, -1, -1)

    if not has_trns:
        out = bytearray(width * height * 3)
        for y in range(height):
            row = scanlines[y * stride : (y + 1) * stride]
            dst = y * width * 3
            if bit_depth == 8:
                out[dst : dst + width * 3] = row[: width * 3]
            else:
                for x in range(width):
                    s = x * 6
                    out[dst] = row[s]
                    out[dst + 1] = row[s + 2]
                    out[dst + 2] = row[s + 4]
                    dst += 3
        return "RGB", bytes(out)

    out = bytearray(width * height * 4)
    for y in range(height):
        row = scanlines[y * stride : (y + 1) * stride]
        dst = y * width * 4
        if bit_depth == 8:
            for x in range(width):
                s = x * 3
                r, g, b = row[s], row[s + 1], row[s + 2]
                a = 0 if (r, g, b) == trns_rgb else 255
                out[dst : dst + 4] = bytes((r, g, b, a))
                dst += 4
        else:
            for x in range(width):
                r16, g16, b16 = struct.unpack_from(">HHH", row, x * 6)
                a = 0 if (r16, g16, b16) == trns_rgb else 255
                out[dst : dst + 4] = bytes((r16 >> 8, g16 >> 8, b16 >> 8, a))
                dst += 4
    return "RGBA", bytes(out)


def _convert_palette(
    scanlines: bytes,
    width: int,
    height: int,
    stride: int,
    bit_depth: int,
    plte: bytes,
    trns: bytes | None,
) -> tuple[str, bytes]:
    pal_count = len(plte) // 3
    has_trns = trns is not None and len(trns) > 0
    if not has_trns:
        out = bytearray(width * height * 3)
        for y in range(height):
            row = scanlines[y * stride : (y + 1) * stride]
            samples = _extract_subbyte_samples(row, width, bit_depth)
            dst = y * width * 3
            for idx in samples:
                if idx >= pal_count:
                    raise CorruptArchiveError(
                        f"PSM: palette index {idx} out of range (count={pal_count})"
                    )
                p = idx * 3
                out[dst : dst + 3] = plte[p : p + 3]
                dst += 3
        return "RGB", bytes(out)

    assert trns is not None
    out = bytearray(width * height * 4)
    for y in range(height):
        row = scanlines[y * stride : (y + 1) * stride]
        samples = _extract_subbyte_samples(row, width, bit_depth)
        dst = y * width * 4
        for idx in samples:
            if idx >= pal_count:
                raise CorruptArchiveError(
                    f"PSM: palette index {idx} out of range (count={pal_count})"
                )
            p = idx * 3
            a = trns[idx] if idx < len(trns) else 255
            out[dst] = plte[p]
            out[dst + 1] = plte[p + 1]
            out[dst + 2] = plte[p + 2]
            out[dst + 3] = a
            dst += 4
    return "RGBA", bytes(out)


def _convert_gray_alpha(
    scanlines: bytes,
    width: int,
    height: int,
    stride: int,
    bit_depth: int,
) -> tuple[str, bytes]:
    out = bytearray(width * height * 4)
    for y in range(height):
        row = scanlines[y * stride : (y + 1) * stride]
        dst = y * width * 4
        if bit_depth == 8:
            for x in range(width):
                g = row[x * 2]
                a = row[x * 2 + 1]
                out[dst : dst + 4] = bytes((g, g, g, a))
                dst += 4
        else:
            for x in range(width):
                g = row[x * 4]
                a = row[x * 4 + 2]
                out[dst : dst + 4] = bytes((g, g, g, a))
                dst += 4
    return "RGBA", bytes(out)


def _convert_rgba(
    scanlines: bytes,
    width: int,
    height: int,
    stride: int,
    bit_depth: int,
) -> tuple[str, bytes]:
    if bit_depth == 8:
        if stride == width * 4:
            return "RGBA", scanlines[: width * height * 4]
        out = bytearray(width * height * 4)
        for y in range(height):
            out[y * width * 4 : (y + 1) * width * 4] = scanlines[
                y * stride : y * stride + width * 4
            ]
        return "RGBA", bytes(out)

    out = bytearray(width * height * 4)
    for y in range(height):
        row = scanlines[y * stride : (y + 1) * stride]
        dst = y * width * 4
        for x in range(width):
            s = x * 8
            out[dst] = row[s]
            out[dst + 1] = row[s + 2]
            out[dst + 2] = row[s + 4]
            out[dst + 3] = row[s + 6]
            dst += 4
    return "RGBA", bytes(out)


def _decode_interlaced_adam7(
    raw: bytes,
    width: int,
    height: int,
    bit_depth: int,
    color_type: int,
    plte: bytes | None,
    trns: bytes | None,
) -> tuple[str, bytes]:
    """Decode Adam7-interlaced PNG raw stream into (mode, pixels)."""
    channels = _CHANNELS_BY_COLOR_TYPE[color_type]
    bits_per_pixel = bit_depth * channels

    # Determine final mode and allocate target buffer
    mode = "L" if (color_type == 0 and trns is None) else (
        "RGB" if (color_type in (2, 3) and trns is None) else "RGBA"
    )
    out_ch = 1 if mode == "L" else (3 if mode == "RGB" else 4)
    canvas = bytearray(width * height * out_ch)

    offset = 0
    for x0, y0, dx, dy in _ADAM7_PASSES:
        if width <= x0 or height <= y0:
            continue
        pw = (width - x0 + dx - 1) // dx
        ph = (height - y0 + dy - 1) // dy
        pass_rows, offset = _unfilter_pass(raw, offset, pw, ph, bits_per_pixel)
        _, pass_px = _decode_rows_to_pixels(
            pass_rows, pw, ph, bit_depth, color_type, plte, trns
        )
        for py in range(ph):
            ty = y0 + py * dy
            src_row = py * pw * out_ch
            for px in range(pw):
                tx = x0 + px * dx
                dst = (ty * width + tx) * out_ch
                src = src_row + px * out_ch
                canvas[dst : dst + out_ch] = pass_px[src : src + out_ch]

    if offset != len(raw):
        raise CorruptArchiveError(
            f"PSM: trailing data in decompressed IDAT ({len(raw) - offset} bytes)"
        )
    return mode, bytes(canvas)


@register_image_decoder
class PsmImageDecoder(NativeImageDecoder):
    """Decoder for PSM obfuscated PNG images (first signature byte 0x89 -> 0xED)."""

    tag: ClassVar[str] = "PSM"
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = "Obfuscated PNG image"
    extensions: ClassVar[tuple[str, ...]] = ("psm",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length >= 0 and reader.length < _SIG_LEN:
            return False
        reader.seek(0)
        return reader.peek(_SIG_LEN) == PSM_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        _check_psm_signature(reader)
        width, height, _bit_depth, _color_type, _interlace, bpp = _parse_ihdr(reader)
        return ImageMeta(width=width, height=height, bpp=bpp, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        _check_psm_signature(reader)
        width, height, bit_depth, color_type, interlace, bpp = _parse_ihdr(reader)

        plte: bytes | None = None
        trns: bytes | None = None
        idat_parts: list[bytes] = []
        saw_iend = False

        while reader.remaining() != 0:
            chunk_type, data = _read_chunk(reader)
            if chunk_type == b"IDAT":
                idat_parts.append(data)
            elif chunk_type == b"PLTE":
                if len(data) == 0 or len(data) % 3 != 0 or len(data) > 256 * 3:
                    raise CorruptArchiveError(f"PSM: invalid PLTE length {len(data)}")
                plte = data
            elif chunk_type == b"tRNS":
                trns = data
            elif chunk_type == b"IEND":
                if len(data) != 0:
                    raise CorruptArchiveError(f"PSM: non-empty IEND chunk ({len(data)} bytes)")
                saw_iend = True
                break
            elif chunk_type == b"IHDR":
                raise CorruptArchiveError("PSM: duplicate IHDR chunk")

        if not saw_iend:
            raise CorruptArchiveError("PSM: missing IEND chunk")
        if not idat_parts:
            raise CorruptArchiveError("PSM: missing IDAT chunk")

        expected_size = _expected_raw_size(width, height, bpp, interlace)
        raw = safe_zlib_decompress(b"".join(idat_parts), max_size=expected_size)
        if len(raw) != expected_size:
            raise CorruptArchiveError(
                f"PSM: decompressed size {len(raw)} != expected {expected_size}"
            )

        if interlace == 0:
            scanlines, _ = _unfilter_pass(raw, 0, width, height, bpp)
            mode, pixels = _decode_rows_to_pixels(
                scanlines, width, height, bit_depth, color_type, plte, trns
            )
        else:
            mode, pixels = _decode_interlaced_adam7(
                raw, width, height, bit_depth, color_type, plte, trns
            )

        return DecodedImage(width=width, height=height, mode=mode, pixels=pixels)
