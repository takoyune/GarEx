"""Pure-Python decoder for SVIU System JBP (JBP1) images.

Reference: https://github.com/morkt/GARbro/blob/master/ArcFormats/Sviu/ImageJBP.cs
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
from garex.errors import CorruptArchiveError

_JBP_SIGNATURE = b"JBP1"
_JBP_META_HEADER_SIZE = 0x20
_JBP_HEADER_SIZE = 0x24
_MAX_FREQ = 2_100_000_000
_QUANT_FLAG = 0x0800_0000

_ZIGZAG_ORDER: tuple[int, ...] = (
     1,  8, 16,  9,  2,  3, 10, 17,
    24, 32, 25, 18, 11,  4,  5, 12,
    19, 26, 33, 40, 48, 41, 34, 27,
    20, 13,  6,  7, 14, 21, 28, 35,
    42, 49, 56, 57, 50, 43, 36, 29,
    22, 15, 23, 30, 37, 44, 51, 58,
    59, 52, 45, 38, 31, 39, 46, 53,
    60, 61, 54, 47, 55, 62, 63,  0,
)


def _reverse_byte_bits(x: int) -> int:
    x = ((x & 0xAA) >> 1) | ((x & 0x55) << 1)
    x = ((x & 0xCC) >> 2) | ((x & 0x33) << 2)
    return ((x >> 4) | (x << 4)) & 0xFF


_BIT_REVERSE: tuple[int, ...] = tuple(_reverse_byte_bits(i) for i in range(256))


def _to_i16(value: int) -> int:
    return ((value & 0xFFFF) ^ 0x8000) - 0x8000


def _clamp_ycc(value: int) -> int:
    v = value - 0x100
    if v <= 0:
        return 0
    if v >= 255:
        return 255
    return v


class _JBitStream:
    """LSB-first (bit-reversed byte) bitstream reader matching Purple.JbpReader.JBitStream."""

    __slots__ = ("_data", "_pos", "_end", "_bits", "_cached")

    def __init__(self, data: bytes, offset: int, length: int) -> None:
        self._data = data
        self._pos = offset
        self._end = offset + length
        self._bits = 0
        self._cached = 0

    def get_bits(self, count: int) -> int:
        if count == 0:
            return 0
        while self._cached < count:
            if self._pos >= self._end:
                raise CorruptArchiveError("JBP: unexpected end of bitstream")
            self._bits = (self._bits << 8) | _BIT_REVERSE[self._data[self._pos]]
            self._pos += 1
            self._cached += 8
        self._cached -= count
        value = (self._bits >> self._cached) & ((1 << count) - 1)
        if self._cached == 0:
            self._bits = 0
        else:
            self._bits &= (1 << self._cached) - 1
        return value

    def get_next_bit(self) -> int:
        return self.get_bits(1)


class _HuffmanTree:
    """16-leaf Huffman tree matching Purple.JbpReader.HuffmanTree."""

    __slots__ = ("base", "_left", "_right", "_leaf_count", "_root")

    def __init__(self, base: bytes, freqs: list[int]) -> None:
        self.base = base
        leaf_count = len(base)
        self._leaf_count = leaf_count
        freq = list(freqs) + [0] * leaf_count
        left = [0] * (leaf_count * 2)
        right = [0] * (leaf_count * 2)
        depth = leaf_count
        limit = _MAX_FREQ - 1

        while depth < len(freq):
            l_idx = -1
            min_freq = limit
            for i in range(depth):
                if freq[i] < min_freq:
                    min_freq = freq[i]
                    l_idx = i

            r_idx = -1
            min_freq = limit
            for i in range(depth):
                if i != l_idx and freq[i] < min_freq:
                    min_freq = freq[i]
                    r_idx = i

            if l_idx < 0 or r_idx < 0:
                break

            left[depth] = l_idx
            right[depth] = r_idx
            freq[depth] = (freq[l_idx] + freq[r_idx]) & 0xFFFFFFFF
            depth += 1
            freq[l_idx] = _MAX_FREQ
            freq[r_idx] = _MAX_FREQ

        self._left = left
        self._right = right
        self._root = depth - 1

    def read(self, bits: _JBitStream) -> int:
        node = self._root
        while node >= self._leaf_count:
            if bits.get_next_bit():
                node = self._right[node]
            else:
                node = self._left[node]
        return node


def _idct_8x8(table: list[int], quant: list[int]) -> None:
    """In-place 8x8 integer inverse DCT matching Purple.JbpReader.Dct."""
    for p in range(8):
        if (
            table[p + 0x08] == 0
            and table[p + 0x10] == 0
            and table[p + 0x18] == 0
            and table[p + 0x20] == 0
            and table[p + 0x28] == 0
            and table[p + 0x30] == 0
            and table[p + 0x38] == 0
        ):
            dc = _to_i16(table[p] * quant[p])
            table[p] = dc
            table[p + 0x08] = dc
            table[p + 0x10] = dc
            table[p + 0x18] = dc
            table[p + 0x20] = dc
            table[p + 0x28] = dc
            table[p + 0x30] = dc
            table[p + 0x38] = dc
        else:
            c = quant[p + 0x10] * table[p + 0x10]
            d = quant[p + 0x30] * table[p + 0x30]
            x = ((c + d) * 35467) >> 16
            c = ((c * 50159) >> 16) + x
            d = ((d * -121094) >> 16) + x
            a = table[p] * quant[p]
            b = table[p + 0x20] * quant[p + 0x20]
            w = a + b + c
            x = a + b - c
            y = a - b + d
            z = a - b - d

            c = table[p + 0x38] * quant[p + 0x38]
            d = table[p + 0x28] * quant[p + 0x28]
            a = table[p + 0x18] * quant[p + 0x18]
            b = table[p + 0x08] * quant[p + 0x08]
            n = ((a + b + c + d) * 77062) >> 16

            u = (
                n
                + ((c * 19571) >> 16)
                + (((c + a) * -128553) >> 16)
                + (((c + b) * -58980) >> 16)
            )
            v = (
                n
                + ((d * 134553) >> 16)
                + (((d + b) * -25570) >> 16)
                + (((d + a) * -167963) >> 16)
            )
            t = (
                n
                + ((b * 98390) >> 16)
                + (((d + b) * -25570) >> 16)
                + (((c + b) * -58980) >> 16)
            )
            s = (
                n
                + ((a * 201373) >> 16)
                + (((c + a) * -128553) >> 16)
                + (((d + a) * -167963) >> 16)
            )

            table[p] = _to_i16(w + t)
            table[p + 0x38] = _to_i16(w - t)
            table[p + 0x08] = _to_i16(y + s)
            table[p + 0x30] = _to_i16(y - s)
            table[p + 0x10] = _to_i16(z + v)
            table[p + 0x28] = _to_i16(z - v)
            table[p + 0x18] = _to_i16(x + u)
            table[p + 0x20] = _to_i16(x - u)

    for row in range(8):
        p = row * 8
        a = table[p]
        c = table[p + 2]
        b = table[p + 4]
        d = table[p + 6]
        x = ((c + d) * 35467) >> 16
        c = ((c * 50159) >> 16) + x
        d = ((d * -121094) >> 16) + x
        w = a + b + c
        x = a + b - c
        y = a - b + d
        z = a - b - d

        d = table[p + 5]
        b = table[p + 1]
        c = table[p + 7]
        a = table[p + 3]
        n = ((a + b + c + d) * 77062) >> 16

        s = (
            n
            + ((a * 201373) >> 16)
            + (((a + c) * -128553) >> 16)
            + (((a + d) * -167963) >> 16)
        )
        t = (
            n
            + ((b * 98390) >> 16)
            + (((b + c) * -58980) >> 16)
            + (((b + d) * -25570) >> 16)
        )
        u = (
            n
            + ((c * 19571) >> 16)
            + (((b + c) * -58980) >> 16)
            + (((a + c) * -128553) >> 16)
        )
        v = (
            n
            + ((d * 134553) >> 16)
            + (((b + d) * -25570) >> 16)
            + (((a + d) * -167963) >> 16)
        )

        table[p] = _to_i16((w + t) >> 3)
        table[p + 7] = _to_i16((w - t) >> 3)
        table[p + 1] = _to_i16((y + s) >> 3)
        table[p + 6] = _to_i16((y - s) >> 3)
        table[p + 2] = _to_i16((z + v) >> 3)
        table[p + 5] = _to_i16((z - v) >> 3)
        table[p + 3] = _to_i16((x + u) >> 3)
        table[p + 4] = _to_i16((x - u) >> 3)


def _ycc_to_rgb_block(
    out: bytearray,
    stride: int,
    dc: int,
    ac: int,
    dct_y: list[int],
    dct_cb: list[int],
    dct_cr: list[int],
    cbcr_src: int,
) -> None:
    """Convert an 8x8 YCbCr block into RGB24 pixels in `out`."""
    y_src = 0
    for _ in range(4):
        for _ in range(4):
            cb = dct_cb[cbcr_src]
            cr = dct_cr[cbcr_src]
            r = (cr * 0x166F0) >> 16
            g = ((cb * 0x5810) >> 16) + ((cr * 0xB6C0) >> 16)
            b = (cb * 0x1C590) >> 16
            c0 = dct_y[y_src] + 0x180
            c1 = dct_y[y_src + 1] + 0x180
            c8 = dct_y[y_src + 8] + 0x180
            c9 = dct_y[y_src + 9] + 0x180

            out[dc] = _clamp_ycc(c0 + r)
            out[ac + 1 - stride] = _clamp_ycc(c0 - g)
            out[ac + 2 - stride] = _clamp_ycc(c0 + b)
            out[ac + 3 - stride] = _clamp_ycc(c1 + r)
            out[ac + 4 - stride] = _clamp_ycc(c1 - g)
            out[ac + 5 - stride] = _clamp_ycc(c1 + b)
            out[ac] = _clamp_ycc(c8 + r)
            out[ac + 1] = _clamp_ycc(c8 - g)
            out[ac + 2] = _clamp_ycc(c8 + b)
            out[ac + 3] = _clamp_ycc(c9 + r)
            out[ac + 4] = _clamp_ycc(c9 - g)
            out[ac + 5] = _clamp_ycc(c9 + b)

            y_src += 2
            dc += 6
            ac += 6
            cbcr_src += 1

        dc += stride * 2 - 24
        ac += stride * 2 - 24
        y_src += 8
        cbcr_src += 4


def _align_dimensions(width: int, height: int, fmt_flags: int) -> tuple[int, int]:
    mode = (fmt_flags >> 28) & 3
    if mode == 0:
        return (width + 7) & ~7, (height + 7) & ~7
    if mode == 1:
        return (width + 0xF) & ~0xF, (height + 0xF) & ~0xF
    if mode == 2:
        return (width + 0x1F) & ~0x1F, (height + 0x0F) & ~0x0F
    raise CorruptArchiveError(f"JBP: unsupported alignment mode {mode}")


def _unpack_jbp(data: bytes, offset: int = 0) -> tuple[int, int, bytes, int]:
    if offset < 0 or offset + _JBP_HEADER_SIZE > len(data):
        raise CorruptArchiveError("JBP: truncated header")
    if data[offset : offset + 4] != _JBP_SIGNATURE:
        raise CorruptArchiveError(
            f"JBP: invalid signature {data[offset : offset + 4]!r}, expected {_JBP_SIGNATURE!r}"
        )

    rel_data_pos, fmt_flags = struct.unpack_from("<iI", data, offset + 4)
    width, height = struct.unpack_from("<HH", data, offset + 0x10)
    dc_len, ac_len = struct.unpack_from("<ii", data, offset + 0x1C)

    validate_image_dimensions(width, height, fmt="JBP")
    aligned_w, aligned_h = _align_dimensions(width, height, fmt_flags)
    validate_image_dimensions(aligned_w, aligned_h, fmt="JBP")

    data_pos = rel_data_pos + offset
    tree_pos = data_pos + 0x80
    quant_pos = tree_pos + 0x10
    bits_offset = quant_pos + 0x80

    if data_pos < offset or dc_len < 0 or ac_len < 0:
        raise CorruptArchiveError(
            f"JBP: invalid section sizes/offset (data_pos={data_pos}, dc={dc_len}, ac={ac_len})"
        )
    if bits_offset + dc_len + ac_len > len(data):
        raise CorruptArchiveError(
            f"JBP: data overflows stream ({bits_offset + dc_len + ac_len} > {len(data)})"
        )

    tree_data = bytes((data[tree_pos + i] + 1) & 0xFF for i in range(0x10))
    dc_freqs = list(struct.unpack_from("<16I", data, data_pos))
    ac_freqs = list(struct.unpack_from("<16I", data, data_pos + 0x40))
    tree_dc = _HuffmanTree(tree_data, dc_freqs)
    tree_ac = _HuffmanTree(tree_data, ac_freqs)

    if fmt_flags & _QUANT_FLAG:
        quant_y = list(data[quant_pos : quant_pos + 0x40])
        quant_c = list(data[quant_pos + 0x40 : quant_pos + 0x80])
    else:
        quant_y = [0] * 0x40
        quant_c = [0] * 0x40

    bits_dc = _JBitStream(data, bits_offset, dc_len)
    bits_ac = _JBitStream(data, bits_offset + dc_len, ac_len)

    blocks_x = aligned_w >> 4
    blocks_y = aligned_h >> 4
    total_blocks = blocks_x * blocks_y

    dc_blocks = [[0] * 6 for _ in range(total_blocks)]
    prev_v = 0
    for i in range(total_blocks):
        block = dc_blocks[i]
        for j in range(6):
            bit_count = tree_dc.read(bits_dc)
            if bit_count > 0:
                v = bits_dc.get_bits(bit_count)
                if v < (1 << (bit_count - 1)):
                    v -= (1 << bit_count) - 1
                prev_v = (prev_v + v) & 0xFFFFFFFF
            block[j] = _to_i16(prev_v)

    stride = aligned_w * 3
    output = bytearray(stride * aligned_h)
    dct_table = [[0] * 64 for _ in range(6)]

    for by in range(blocks_y):
        dst1 = by * stride * 16
        dst2 = dst1 + stride * 9
        row_base = by * blocks_x

        for bx in range(blocks_x):
            for tbl in dct_table:
                tbl[:] = [0] * 64

            dc_vals = dc_blocks[row_base + bx]
            for n in range(6):
                tbl = dct_table[n]
                tbl[0] = dc_vals[n]
                i = 0
                while i < 63:
                    bit_count = tree_ac.read(bits_ac)
                    if bit_count == 15:
                        break
                    if bit_count == 0:
                        node_idx = 0
                        while bits_ac.get_next_bit() != 0:
                            node_idx += 1
                            if node_idx >= len(tree_ac.base):
                                raise CorruptArchiveError("JBP: AC zero-run index out of bounds")
                        i += tree_ac.base[node_idx]
                    else:
                        v = bits_ac.get_bits(bit_count)
                        if v < (1 << (bit_count - 1)):
                            v -= (1 << bit_count) - 1
                        tbl[_ZIGZAG_ORDER[i]] = _to_i16(v)
                        i += 1

            _idct_8x8(dct_table[0], quant_y)
            _idct_8x8(dct_table[1], quant_y)
            _idct_8x8(dct_table[2], quant_y)
            _idct_8x8(dct_table[3], quant_y)
            _idct_8x8(dct_table[4], quant_c)
            _idct_8x8(dct_table[5], quant_c)

            _ycc_to_rgb_block(output, stride, dst1, dst1 + stride, dct_table[0], dct_table[4], dct_table[5], 0)
            _ycc_to_rgb_block(output, stride, dst1 + 24, dst1 + stride + 24, dct_table[1], dct_table[4], dct_table[5], 4)
            _ycc_to_rgb_block(output, stride, dst2 - stride, dst2, dct_table[2], dct_table[4], dct_table[5], 32)
            _ycc_to_rgb_block(output, stride, dst2 - stride + 24, dst2 + 24, dct_table[3], dct_table[4], dct_table[5], 36)

            dst1 += 48
            dst2 += 48

    if width == aligned_w and height == aligned_h:
        return width, height, bytes(output), stride

    row_bytes = width * 3
    cropped = bytearray(row_bytes * height)
    for y in range(height):
        src_off = y * stride
        dst_off = y * row_bytes
        cropped[dst_off : dst_off + row_bytes] = output[src_off : src_off + row_bytes]
    return width, height, bytes(cropped), row_bytes


@register_image_decoder
class SviuJbpDecoder(NativeImageDecoder):
    """Decoder for SVIU System JBP (JBP1) DCT-compressed images."""

    tag: ClassVar[str] = "JBP"
    description: ClassVar[str] = "SVIU System image format"
    extensions: ClassVar[tuple[str, ...]] = ("jbp",)
    aliases: ClassVar[tuple[str, ...]] = ()

    def probe(self, reader: BinaryReader) -> bool:
        if reader.length >= 0 and reader.length < _JBP_META_HEADER_SIZE:
            return False
        reader.seek(0)
        header = reader.peek(_JBP_META_HEADER_SIZE)
        return len(header) >= _JBP_META_HEADER_SIZE and header[:4] == _JBP_SIGNATURE

    def read_meta(self, reader: BinaryReader) -> ImageMeta:
        reader.seek(0)
        header = reader.read(_JBP_META_HEADER_SIZE)
        if header[:4] != _JBP_SIGNATURE:
            raise CorruptArchiveError(
                f"JBP: invalid signature {header[:4]!r}, expected {_JBP_SIGNATURE!r}"
            )
        width, height = struct.unpack_from("<HH", header, 0x10)
        validate_image_dimensions(width, height, fmt=self.tag)
        return ImageMeta(width=width, height=height, bpp=24, format=self.tag)

    def decode(self, reader: BinaryReader) -> DecodedImage:
        reader.seek(0)
        if reader.length >= 0:
            data = reader.read(reader.length)
        else:
            data = reader.read()
        width, height, rgb, _ = _unpack_jbp(data, 0)
        return DecodedImage(width=width, height=height, mode="RGB", pixels=rgb)
