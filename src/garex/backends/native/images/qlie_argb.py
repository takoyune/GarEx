"""ARGB (QLIE JPEG + PNG alpha mask) image decoder (Pure Python, stdlib only).

Reference:
- Upstream: https://github.com/morkt/GARbro/blob/master/ArcFormats/Qlie/ImageARGB.cs
- Specification: docs/formats/IMG_ARGB.md
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import ClassVar

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    ImageMeta,
    NativeImageDecoder,
    register_image_decoder,
    validate_image_dimensions,
)
from garex.backends.native.images.psm import PSM_SIGNATURE, PsmImageDecoder
from garex.errors import CorruptArchiveError, UnsupportedFormatError

ARGB_MAGIC = b"ARGBSaveData1\x00"
_ARGB_VERSION_BYTE = 3
_HEADER_SIZE = 0x19  # 25 bytes
_IMAGE_OFFSET = 0x19
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SOI = b"\xff\xd8"

_JPEG_SOF_MARKERS = frozenset(
    {
        0xC0, 0xC1, 0xC2, 0xC3,
        0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB,
        0xCD, 0xCE, 0xCF,
    }
)
_JPEG_SUPPORTED_SOF = frozenset({0xC0, 0xC1})  # Baseline / Extended Sequential DCT
_JPEG_STANDALONE_MARKERS = frozenset({0xD8, 0xD9, *range(0xD0, 0xD8), 0x01})

# Zig-zag order mapping from scan index (0..63) to row-major 8x8 index.
_ZIGZAG: tuple[int, ...] = (
     0,  1,  8, 16,  9,  2,  3, 10,
    17, 24, 32, 25, 18, 11,  4,  5,
    12, 19, 26, 33, 40, 48, 41, 34,
    27, 20, 13,  6,  7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36,
    29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46,
    53, 60, 61, 54, 47, 55, 62, 63,
)

# Precomputed 8x8 IDCT basis matrix: basis[u][x] = C(u) * cos((2x+1)u*pi/16)
_IDCT_BASIS: tuple[tuple[float, ...], ...] = tuple(
    tuple(
        (0.5 / math.sqrt(2.0) if u == 0 else 0.5)
        * math.cos(((2 * x + 1) * u * math.pi) / 16.0)
        for x in range(8)
    )
    for u in range(8)
)


@dataclass(frozen=True)
class _ArgbHeader:
    image_offset: int
    image_length: int
    mask_length: int


@dataclass(frozen=True)
class _JpegComponent:
    comp_id: int
    h_samp: int
    v_samp: int
    qt_id: int


@dataclass(frozen=True)
class _HuffmanTable:
    by_len: dict[int, dict[int, int]]
    max_len: int


def _read_argb_header(reader: BinaryReader) -> _ArgbHeader:
    """Validate and parse the 25-byte ARGBSaveData1 header."""
    if reader.length >= 0 and reader.length < _HEADER_SIZE:
        raise CorruptArchiveError(
            f"ARGB: stream too short for header ({reader.length} bytes)"
        )
    reader.seek(0)
    header = reader.read_exact(_HEADER_SIZE)
    if header[:14] != ARGB_MAGIC or header[0x10] != _ARGB_VERSION_BYTE:
        raise CorruptArchiveError(
            f"ARGB: invalid header signature {header[:14]!r} (type={header[0x10]})"
        )
    image_length, mask_length = struct.unpack_from("<II", header, 0x11)
    if image_length == 0:
        raise CorruptArchiveError("ARGB: embedded JPEG image length is zero")
    if mask_length == 0:
        raise CorruptArchiveError("ARGB: embedded PNG mask length is zero")
    if reader.length >= 0:
        if _IMAGE_OFFSET + image_length > reader.length:
            raise CorruptArchiveError(
                f"ARGB: JPEG payload ({image_length} bytes at 0x{_IMAGE_OFFSET:X}) "
                f"exceeds stream length {reader.length}"
            )
        mask_offset = _IMAGE_OFFSET + image_length
        if mask_offset + mask_length > reader.length:
            raise CorruptArchiveError(
                f"ARGB: PNG mask payload ({mask_length} bytes at 0x{mask_offset:X}) "
                f"exceeds stream length {reader.length}"
            )
    return _ArgbHeader(
        image_offset=_IMAGE_OFFSET,
        image_length=image_length,
        mask_length=mask_length,
    )


def _clamp_u8(val: float) -> int:
    ival = int(round(val))
    if ival < 0:
        return 0
    if ival > 255:
        return 255
    return ival


def _parse_jpeg_meta(data: bytes) -> tuple[int, int]:
    """Parse (width, height) from a JPEG byte stream."""
    total = len(data)
    if total < 4 or data[:2] != _JPEG_SOI:
        raise CorruptArchiveError("ARGB: invalid embedded JPEG signature")

    pos = 2
    while pos < total:
        if data[pos] != 0xFF:
            raise CorruptArchiveError(
                f"ARGB: expected JPEG marker prefix at offset {pos}"
            )
        while pos < total and data[pos] == 0xFF:
            pos += 1
        if pos >= total:
            break
        marker = data[pos]
        pos += 1

        if marker in (0xD9, 0xDA):  # EOI or SOS before SOF
            break
        if marker in _JPEG_STANDALONE_MARKERS:
            continue

        if pos + 2 > total:
            raise CorruptArchiveError(
                f"ARGB: truncated JPEG segment length at offset {pos}"
            )
        seg_len = struct.unpack_from(">H", data, pos)[0]
        if seg_len < 2 or pos + seg_len > total:
            raise CorruptArchiveError(
                f"ARGB: invalid JPEG segment length {seg_len} at offset {pos}"
            )

        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 8:
                raise CorruptArchiveError("ARGB: truncated JPEG SOF segment")
            precision = data[pos + 2]
            height, width, components = struct.unpack_from(">HHB", data, pos + 3)
            validate_image_dimensions(width, height, fmt="ARGB")
            if precision != 8 or components <= 0:
                raise CorruptArchiveError(
                    f"ARGB: unsupported JPEG precision={precision}, components={components}"
                )
            return width, height

        pos += seg_len

    raise CorruptArchiveError("ARGB: JPEG SOF marker not found")


def _build_huffman_table(counts: bytes, symbols: bytes) -> _HuffmanTable:
    by_len: dict[int, dict[int, int]] = {}
    code = 0
    idx = 0
    max_len = 0
    for bit_len in range(1, 17):
        n = counts[bit_len - 1]
        if n > 0:
            max_len = bit_len
            level: dict[int, int] = {}
            for _ in range(n):
                if idx >= len(symbols):
                    raise CorruptArchiveError("ARGB: truncated JPEG Huffman symbols")
                level[code] = symbols[idx]
                code += 1
                idx += 1
            by_len[bit_len] = level
        code <<= 1
    return _HuffmanTable(by_len=by_len, max_len=max_len)


class _JpegBitReader:
    """Bit reader over JPEG entropy-coded data with byte-stuffing handling."""

    def __init__(self, data: bytes, pos: int) -> None:
        self._data = data
        self._total = len(data)
        self.pos = pos
        self._buf = 0
        self._nbits = 0
        self.hit_marker: int | None = None

    def reset_for_restart(self) -> None:
        self._buf = 0
        self._nbits = 0
        self.hit_marker = None

    def _next_byte(self) -> int:
        if self.pos >= self._total:
            return 0
        b = self._data[self.pos]
        self.pos += 1
        if b == 0xFF:
            if self.pos >= self._total:
                return 0xFF
            nxt = self._data[self.pos]
            if nxt == 0x00:
                self.pos += 1
                return 0xFF
            # Unexpected marker encountered in entropy stream
            self.hit_marker = nxt
            self.pos += 1
            return 0
        return b

    def read_bits(self, count: int) -> int:
        if count == 0:
            return 0
        while self._nbits < count:
            byte = self._next_byte()
            self._buf = (self._buf << 8) | byte
            self._nbits += 8
        self._nbits -= count
        val = (self._buf >> self._nbits) & ((1 << count) - 1)
        self._buf &= (1 << self._nbits) - 1
        return val

    def decode_huffman(self, table: _HuffmanTable) -> int:
        code = 0
        for bit_len in range(1, table.max_len + 1):
            code = (code << 1) | self.read_bits(1)
            level = table.by_len.get(bit_len)
            if level is not None and code in level:
                return level[code]
        raise CorruptArchiveError("ARGB: invalid JPEG Huffman code")


def _extend(value: int, size: int) -> int:
    if size == 0:
        return 0
    if value < (1 << (size - 1)):
        return value - ((1 << size) - 1)
    return value


def _idct_8x8(coeffs_zigzag: list[int], quant: list[int]) -> list[int]:
    """Dequantize a 64-element zig-zag block and compute an 8x8 spatial block."""
    spatial = [0.0] * 64
    for i in range(64):
        spatial[_ZIGZAG[i]] = float(coeffs_zigzag[i] * quant[i])

    # 1D IDCT along rows
    tmp = [0.0] * 64
    for y in range(8):
        row = y * 8
        for x in range(8):
            acc = 0.0
            for u in range(8):
                acc += spatial[row + u] * _IDCT_BASIS[u][x]
            tmp[row + x] = acc

    # 1D IDCT along columns + level shift (+128) + clamp
    out = [0] * 64
    for x in range(8):
        for y in range(8):
            acc = 0.0
            for v in range(8):
                acc += tmp[v * 8 + x] * _IDCT_BASIS[v][y]
            out[y * 8 + x] = _clamp_u8(acc + 128.0)
    return out


def _decode_baseline_jpeg(data: bytes) -> tuple[int, int, bytes]:
    """Decode a baseline/sequential 8-bit JPEG (grayscale or YCbCr) into RGB bytes."""
    total = len(data)
    if total < 4 or data[:2] != _JPEG_SOI:
        raise CorruptArchiveError("ARGB: invalid embedded JPEG signature")

    quant_tables: dict[int, list[int]] = {}
    dc_tables: dict[int, _HuffmanTable] = {}
    ac_tables: dict[int, _HuffmanTable] = {}
    components: list[_JpegComponent] = []
    width = 0
    height = 0
    restart_interval = 0
    pos = 2
    sos_seen = False
    scan_order: list[tuple[int, int, int]] = []  # (comp_index, dc_id, ac_id)

    while pos < total:
        if data[pos] != 0xFF:
            raise CorruptArchiveError(
                f"ARGB: expected JPEG marker prefix at offset {pos}"
            )
        while pos < total and data[pos] == 0xFF:
            pos += 1
        if pos >= total:
            break
        marker = data[pos]
        pos += 1

        if marker == 0xD9:  # EOI
            break
        if marker in _JPEG_STANDALONE_MARKERS:
            continue

        if pos + 2 > total:
            raise CorruptArchiveError(
                f"ARGB: truncated JPEG segment length at offset {pos}"
            )
        seg_len = struct.unpack_from(">H", data, pos)[0]
        if seg_len < 2 or pos + seg_len > total:
            raise CorruptArchiveError(
                f"ARGB: invalid JPEG segment length {seg_len} at offset {pos}"
            )
        payload = data[pos + 2 : pos + seg_len]
        pos += seg_len

        if marker == 0xDB:  # DQT
            off = 0
            while off < len(payload):
                pq_tq = payload[off]
                off += 1
                pq = pq_tq >> 4
                tq = pq_tq & 0x0F
                if pq == 0:
                    if off + 64 > len(payload):
                        raise CorruptArchiveError("ARGB: truncated 8-bit DQT table")
                    quant_tables[tq] = list(payload[off : off + 64])
                    off += 64
                elif pq == 1:
                    if off + 128 > len(payload):
                        raise CorruptArchiveError("ARGB: truncated 16-bit DQT table")
                    quant_tables[tq] = list(struct.unpack_from(">64H", payload, off))
                    off += 128
                else:
                    raise CorruptArchiveError(f"ARGB: invalid DQT precision {pq}")

        elif marker == 0xC4:  # DHT
            off = 0
            while off < len(payload):
                tc_th = payload[off]
                off += 1
                tc = tc_th >> 4
                th = tc_th & 0x0F
                if off + 16 > len(payload):
                    raise CorruptArchiveError("ARGB: truncated DHT counts")
                counts = payload[off : off + 16]
                off += 16
                sym_count = sum(counts)
                if off + sym_count > len(payload):
                    raise CorruptArchiveError("ARGB: truncated DHT symbols")
                symbols = payload[off : off + sym_count]
                off += sym_count
                table = _build_huffman_table(counts, symbols)
                if tc == 0:
                    dc_tables[th] = table
                elif tc == 1:
                    ac_tables[th] = table
                else:
                    raise CorruptArchiveError(f"ARGB: invalid DHT class {tc}")

        elif marker == 0xDD:  # DRI
            if len(payload) < 2:
                raise CorruptArchiveError("ARGB: truncated DRI segment")
            restart_interval = struct.unpack_from(">H", payload, 0)[0]

        elif marker in _JPEG_SOF_MARKERS:
            if marker not in _JPEG_SUPPORTED_SOF:
                raise UnsupportedFormatError(
                    f"ARGB: unsupported JPEG SOF marker 0xFF{marker:02X}"
                )
            if len(payload) < 6:
                raise CorruptArchiveError("ARGB: truncated JPEG SOF segment")
            precision = payload[0]
            height, width, comp_count = struct.unpack_from(">HHB", payload, 1)
            validate_image_dimensions(width, height, fmt="ARGB")
            if precision != 8:
                raise UnsupportedFormatError(
                    f"ARGB: unsupported JPEG bit precision {precision}"
                )
            if comp_count not in (1, 3):
                raise UnsupportedFormatError(
                    f"ARGB: unsupported JPEG component count {comp_count}"
                )
            if len(payload) < 6 + comp_count * 3:
                raise CorruptArchiveError("ARGB: truncated JPEG SOF components")
            components = []
            for i in range(comp_count):
                cid, hv, qt_id = payload[6 + i * 3 : 9 + i * 3]
                h_samp = hv >> 4
                v_samp = hv & 0x0F
                if h_samp == 0 or v_samp == 0:
                    raise CorruptArchiveError(
                        f"ARGB: invalid JPEG sampling factor {h_samp}x{v_samp}"
                    )
                components.append(
                    _JpegComponent(comp_id=cid, h_samp=h_samp, v_samp=v_samp, qt_id=qt_id)
                )

        elif marker == 0xDA:  # SOS
            if not components:
                raise CorruptArchiveError("ARGB: JPEG SOS before SOF")
            if len(payload) < 1:
                raise CorruptArchiveError("ARGB: truncated JPEG SOS segment")
            ns = payload[0]
            if len(payload) < 1 + ns * 2 + 3:
                raise CorruptArchiveError("ARGB: truncated JPEG SOS parameters")
            comp_by_id = {c.comp_id: idx for idx, c in enumerate(components)}
            scan_order = []
            for i in range(ns):
                cs, td_ta = payload[1 + i * 2 : 3 + i * 2]
                if cs not in comp_by_id:
                    raise CorruptArchiveError(f"ARGB: unknown JPEG component id {cs}")
                scan_order.append((comp_by_id[cs], td_ta >> 4, td_ta & 0x0F))
            sos_seen = True
            break

    if not sos_seen or not components:
        raise CorruptArchiveError("ARGB: incomplete JPEG stream (missing SOF/SOS)")

    for comp_idx, dc_id, ac_id in scan_order:
        if components[comp_idx].qt_id not in quant_tables:
            raise CorruptArchiveError(
                f"ARGB: missing JPEG quantization table {components[comp_idx].qt_id}"
            )
        if dc_id not in dc_tables or ac_id not in ac_tables:
            raise CorruptArchiveError(
                f"ARGB: missing JPEG Huffman table (dc={dc_id}, ac={ac_id})"
            )

    max_h = max(c.h_samp for c in components)
    max_v = max(c.v_samp for c in components)
    mcu_w = max_h * 8
    mcu_h = max_v * 8
    mcus_x = (width + mcu_w - 1) // mcu_w
    mcus_y = (height + mcu_h - 1) // mcu_h
    pad_w = mcus_x * mcu_w
    pad_h = mcus_y * mcu_h

    planes: list[bytearray] = [
        bytearray((mcus_x * c.h_samp * 8) * (mcus_y * c.v_samp * 8))
        for c in components
    ]
    plane_widths = [mcus_x * c.h_samp * 8 for c in components]

    reader = _JpegBitReader(data, pos)
    dc_pred = [0] * len(components)
    mcu_index = 0

    for my in range(mcus_y):
        for mx in range(mcus_x):
            if restart_interval > 0 and mcu_index > 0 and mcu_index % restart_interval == 0:
                dc_pred = [0] * len(components)
                reader.reset_for_restart()
                # Advance past optional RST0..RST7 marker if aligned at byte boundary
                while reader.pos + 1 < total and data[reader.pos] == 0xFF and 0xD0 <= data[reader.pos + 1] <= 0xD7:
                    reader.pos += 2
                    break

            for comp_idx, dc_id, ac_id in scan_order:
                comp = components[comp_idx]
                qt = quant_tables[comp.qt_id]
                dc_tbl = dc_tables[dc_id]
                ac_tbl = ac_tables[ac_id]
                plane = planes[comp_idx]
                pw = plane_widths[comp_idx]

                for bv in range(comp.v_samp):
                    for bh in range(comp.h_samp):
                        coeffs = [0] * 64
                        dc_size = reader.decode_huffman(dc_tbl)
                        dc_diff = _extend(reader.read_bits(dc_size), dc_size)
                        dc_pred[comp_idx] += dc_diff
                        coeffs[0] = dc_pred[comp_idx]

                        k = 1
                        while k < 64:
                            rs = reader.decode_huffman(ac_tbl)
                            if rs == 0x00:  # EOB
                                break
                            if rs == 0xF0:  # ZRL
                                k += 16
                                continue
                            run = rs >> 4
                            size = rs & 0x0F
                            k += run
                            if k >= 64:
                                raise CorruptArchiveError(
                                    "ARGB: JPEG AC coefficient index out of range"
                                )
                            coeffs[k] = _extend(reader.read_bits(size), size)
                            k += 1

                        block = _idct_8x8(coeffs, qt)
                        bx = (mx * comp.h_samp + bh) * 8
                        by = (my * comp.v_samp + bv) * 8
                        for row in range(8):
                            dst = (by + row) * pw + bx
                            src = row * 8
                            plane[dst : dst + 8] = bytes(block[src : src + 8])
            mcu_index += 1

    # Assemble RGB buffer with component upsampling
    rgb = bytearray(width * height * 3)
    if len(components) == 1:
        p0 = planes[0]
        pw0 = plane_widths[0]
        dst = 0
        for y in range(height):
            row_off = y * pw0
            for x in range(width):
                v = p0[row_off + x]
                rgb[dst] = v
                rgb[dst + 1] = v
                rgb[dst + 2] = v
                dst += 3
        return width, height, bytes(rgb)

    py, pcb, pcr = planes[0], planes[1], planes[2]
    wy, wcb, wcr = plane_widths[0], plane_widths[1], plane_widths[2]
    hy, vy = components[0].h_samp, components[0].v_samp
    hcb, vcb = components[1].h_samp, components[1].v_samp
    hcr, vcr = components[2].h_samp, components[2].v_samp
    dst = 0
    for y in range(height):
        yy = (y * vy) // max_v * wy
        ycb = (y * vcb) // max_v * wcb
        ycr = (y * vcr) // max_v * wcr
        for x in range(width):
            yv = py[yy + (x * hy) // max_h]
            cb = pcb[ycb + (x * hcb) // max_h] - 128
            cr = pcr[ycr + (x * hcr) // max_h] - 128
            rgb[dst] = _clamp_u8(yv + 1.402 * cr)
            rgb[dst + 1] = _clamp_u8(yv - 0.344136 * cb - 0.714136 * cr)
            rgb[dst + 2] = _clamp_u8(yv + 1.772 * cb)
            dst += 3
    _ = pad_w, pad_h
    return width, height, bytes(rgb)


def _mask_to_alpha(mask: DecodedImage) -> bytes:
    """Convert a decoded PNG mask (L, RGB, or RGBA) to 8-bit grayscale alpha."""
    if mask.mode == "L":
        return mask.pixels
    count = mask.width * mask.height
    out = bytearray(count)
    src = mask.pixels
    if mask.mode == "RGB":
        j = 0
        for i in range(count):
            r = src[j]
            g = src[j + 1]
            b = src[j + 2]
            out[i] = (r * 2126 + g * 7152 + b * 722) // 10000
            j += 3
        return bytes(out)
    if mask.mode == "RGBA":
        j = 0
        for i in range(count):
            r = src[j]
            g = src[j + 1]
            b = src[j + 2]
            out[i] = (r * 2126 + g * 7152 + b * 722) // 10000
            j += 4
        return bytes(out)
    raise CorruptArchiveError(f"ARGB: unsupported decoded mask mode {mask.mode!r}")


@register_image_decoder
class QlieArgbDecoder(NativeImageDecoder):
    """Decoder for QLIE ARGB images (embedded JPEG RGB + PNG alpha mask)."""

    tag: ClassVar[str] = "ARGB"
    kind: ClassVar[str] = "image"
    description: ClassVar[str] = "QLIE image format"
    extensions: ClassVar[tuple[str, ...]] = ()
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length >= 0 and reader.length < _HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_HEADER_SIZE)
        if len(header) < _HEADER_SIZE:
            return False
        return header[:14] == ARGB_MAGIC and header[0x10] == _ARGB_VERSION_BYTE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        hdr = _read_argb_header(reader)
        reader.seek(hdr.image_offset)
        jpeg_bytes = reader.read_exact(hdr.image_length)
        width, height = _parse_jpeg_meta(jpeg_bytes)
        return ImageMeta(width=width, height=height, bpp=32, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        hdr = _read_argb_header(reader)
        reader.seek(hdr.image_offset)
        jpeg_bytes = reader.read_exact(hdr.image_length)
        mask_bytes = reader.read_exact(hdr.mask_length)

        width, height, rgb = _decode_baseline_jpeg(jpeg_bytes)

        if len(mask_bytes) < 8 or mask_bytes[:8] != _PNG_SIGNATURE:
            raise CorruptArchiveError("ARGB: invalid embedded PNG mask signature")

        mask_reader = BinaryReader(
            PSM_SIGNATURE + mask_bytes[8:],
            name=f"{reader.name}#mask",
        )
        mask = PsmImageDecoder().decode(mask_reader)
        if mask.width != width or mask.height != height:
            raise CorruptArchiveError(
                f"ARGB: bitmap and mask dimensions mismatch "
                f"({width}x{height} vs {mask.width}x{mask.height})"
            )

        alpha = _mask_to_alpha(mask)
        count = width * height
        rgba = bytearray(count * 4)
        rgba[0::4] = rgb[0::3]
        rgba[1::4] = rgb[1::3]
        rgba[2::4] = rgb[2::3]
        rgba[3::4] = alpha
        return DecodedImage(width=width, height=height, mode="RGBA", pixels=bytes(rgba))
