"""Integration tests for the pure-Python SVIU JBP (JBP1) image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    encode_png,
    get_native_image_decoder,
)
from garex.backends.native.images.sviu_jbp import (
    SviuJbpDecoder,
    _HuffmanTree,
    _clamp_ycc,
    _reverse_byte_bits,
)
from garex.errors import CorruptArchiveError


class _BitWriter:
    """LSB-first (bit-reversed byte) bitstream writer matching _JBitStream."""

    def __init__(self) -> None:
        self._bits: list[int] = []

    def write_bits(self, value: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            self._bits.append((value >> shift) & 1)

    def to_bytes(self) -> bytes:
        out = bytearray()
        for i in range(0, len(self._bits), 8):
            chunk = self._bits[i : i + 8]
            byte = 0
            for bit in chunk:
                byte = (byte << 1) | bit
            byte <<= 8 - len(chunk)
            out.append(_reverse_byte_bits(byte))
        return bytes(out)


def _huffman_codes(freqs: list[int]) -> dict[int, list[int]]:
    """Build symbol -> bit list mapping using the decoder's exact _HuffmanTree."""
    tree = _HuffmanTree(bytes(range(1, 17)), freqs)
    codes: dict[int, list[int]] = {}

    def walk(node: int, path: list[int]) -> None:
        if node < tree._leaf_count:
            codes[node] = path
            return
        walk(tree._left[node], path + [0])
        walk(tree._right[node], path + [1])

    walk(tree._root, [])
    return codes


def _encode_signed_value(writer: _BitWriter, value: int, codes: dict[int, list[int]]) -> None:
    if value == 0:
        for b in codes[0]:
            writer.write_bits(b, 1)
        return
    if value > 0:
        bit_count = value.bit_length()
        encoded = value
    else:
        bit_count = (-value).bit_length()
        encoded = value + (1 << bit_count) - 1
    for b in codes[bit_count]:
        writer.write_bits(b, 1)
    writer.write_bits(encoded, bit_count)


def _build_jbp1(
    width: int,
    height: int,
    *,
    fmt_flags: int = 0x1800_0000,
    dc_values: list[list[int]] | None = None,
    ac_blocks: list[list[tuple[int, int]]] | None = None,
    quant_y: list[int] | None = None,
    quant_c: list[int] | None = None,
    data_pos: int = 0x24,
) -> bytes:
    """Build a synthetic valid JBP1 image buffer.

    `ac_blocks` is a list of 6-block lists (one per macroblock), each entry
    containing `(skip_run, value)` pairs terminated automatically by EOB (15).
    """
    mode = (fmt_flags >> 28) & 3
    if mode == 0:
        aw, ah = (width + 7) & ~7, (height + 7) & ~7
    elif mode == 1:
        aw, ah = (width + 0xF) & ~0xF, (height + 0xF) & ~0xF
    elif mode == 2:
        aw, ah = (width + 0x1F) & ~0x1F, (height + 0x0F) & ~0x0F
    else:
        aw, ah = width, height

    total_blocks = (aw >> 4) * (ah >> 4)
    if dc_values is None:
        dc_values = [[0] * 6 for _ in range(total_blocks)]

    # Equal non-zero frequencies produce balanced 4-bit codes for all 16 leaves.
    dc_freqs = [100] * 16
    ac_freqs = [100] * 16
    dc_codes = _huffman_codes(dc_freqs)
    ac_codes = _huffman_codes(ac_freqs)

    dc_writer = _BitWriter()
    prev = 0
    for block in dc_values:
        for val in block:
            delta = val - prev
            prev = val
            _encode_signed_value(dc_writer, delta, dc_codes)
    dc_bytes = dc_writer.to_bytes()

    ac_writer = _BitWriter()
    for mb_idx in range(total_blocks):
        for blk_idx in range(6):
            pairs = (
                ac_blocks[mb_idx * 6 + blk_idx]
                if ac_blocks is not None and mb_idx * 6 + blk_idx < len(ac_blocks)
                else []
            )
            for skip, val in pairs:
                if skip > 0:
                    # run_base is [1, 2, ..., 16] so node_idx = skip - 1
                    for b in ac_codes[0]:
                        ac_writer.write_bits(b, 1)
                    for _ in range(skip - 1):
                        ac_writer.write_bits(1, 1)
                    ac_writer.write_bits(0, 1)
                _encode_signed_value(ac_writer, val, ac_codes)
            for b in ac_codes[15]:
                ac_writer.write_bits(b, 1)
    ac_bytes = ac_writer.to_bytes()

    header = bytearray(data_pos)
    header[0:4] = b"JBP1"
    struct.pack_into("<iI", header, 0x04, data_pos, fmt_flags)
    struct.pack_into("<HH", header, 0x10, width, height)
    struct.pack_into("<ii", header, 0x1C, len(dc_bytes), len(ac_bytes))

    qy = bytes(quant_y if quant_y is not None else ([1] + [0] * 63))
    qc = bytes(quant_c if quant_c is not None else ([1] + [0] * 63))
    tree_data = bytes(range(16))  # decoder adds 1 -> [1..16]

    payload = (
        struct.pack("<16I", *dc_freqs)
        + struct.pack("<16I", *ac_freqs)
        + tree_data
        + qy
        + qc
        + dc_bytes
        + ac_bytes
    )
    return bytes(header) + payload


def test_registry_lookup() -> None:
    dec = get_native_image_decoder("JBP")
    assert isinstance(dec, SviuJbpDecoder)
    assert dec.tag == "JBP"
    assert "jbp" in dec.extensions


def test_probe_valid_and_invalid() -> None:
    dec = SviuJbpDecoder()
    assert dec.probe(BinaryReader(_build_jbp1(16, 16))) is True
    assert dec.probe(BinaryReader(b"NOPE" + b"\x00" * 40)) is False
    assert dec.probe(BinaryReader(b"JBP1" + b"\x00" * 8)) is False


def test_read_meta_invalid_signature_and_dimensions() -> None:
    dec = SviuJbpDecoder()
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(b"BAD!" + b"\x00" * 0x20))

    zero_dim = bytearray(0x24)
    zero_dim[0:4] = b"JBP1"
    struct.pack_into("<HH", zero_dim, 0x10, 0, 16)
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(bytes(zero_dim)))

    huge_dim = bytearray(0x24)
    huge_dim[0:4] = b"JBP1"
    struct.pack_into("<HH", huge_dim, 0x10, MAX_IMAGE_DIM + 1, 16)
    with pytest.raises(CorruptArchiveError):
        dec.read_meta(BinaryReader(bytes(huge_dim)))


def test_decode_corrupt_header_and_bounds() -> None:
    dec = SviuJbpDecoder()

    # Too short for JbpReader header (0x24)
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(b"JBP1" + b"\x00" * 0x1C))

    # Unsupported alignment mode (3)
    bad_mode = _build_jbp1(16, 16, fmt_flags=0x3800_0000)
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(bad_mode))

    # Negative data_pos
    neg_pos = bytearray(_build_jbp1(16, 16))
    struct.pack_into("<i", neg_pos, 0x04, -1)
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(bytes(neg_pos)))

    # Overflowing dc_length
    bad_dc = bytearray(_build_jbp1(16, 16))
    struct.pack_into("<i", bad_dc, 0x1C, 999_999)
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(bytes(bad_dc)))

    # Truncated DC bitstream
    trunc = _build_jbp1(16, 16)
    buf = bytearray(trunc)
    struct.pack_into("<i", buf, 0x1C, 1)
    with pytest.raises(CorruptArchiveError):
        dec.decode(BinaryReader(bytes(buf)))


def test_decode_dc_only_solid_color_and_encode_png() -> None:
    # The 8x8 IDCT scales DC-only values by 1/8 (arithmetic shift >> 3).
    y_dc, cb_dc, cr_dc = 80, 32, -64
    data = _build_jbp1(
        16,
        16,
        dc_values=[[y_dc, y_dc, y_dc, y_dc, cb_dc, cr_dc]],
        quant_y=[1] + [0] * 63,
        quant_c=[1] + [0] * 63,
    )
    dec = SviuJbpDecoder()
    meta = dec.read_meta(BinaryReader(data))
    assert meta.width == 16
    assert meta.height == 16
    assert meta.bpp == 24
    assert meta.format == "JBP"

    img = dec.decode(BinaryReader(data))
    assert img.width == 16
    assert img.height == 16
    assert img.mode == "RGB"
    assert len(img.pixels) == 16 * 16 * 3

    y_val, cb_val, cr_val = y_dc >> 3, cb_dc >> 3, cr_dc >> 3
    expected_r = _clamp_ycc(y_val + 0x180 + ((cr_val * 0x166F0) >> 16))
    expected_g = _clamp_ycc(
        y_val + 0x180 - (((cb_val * 0x5810) >> 16) + ((cr_val * 0xB6C0) >> 16))
    )
    expected_b = _clamp_ycc(y_val + 0x180 + ((cb_val * 0x1C590) >> 16))
    expected_pixel = bytes((expected_r, expected_g, expected_b))
    assert img.pixels[:3] == expected_pixel
    assert img.pixels == expected_pixel * (16 * 16)

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    w, h, bit_depth, color_type = struct.unpack_from(">IIBB", png, 16)
    assert (w, h, bit_depth, color_type) == (16, 16, 8, 2)


def test_decode_unaligned_crop_and_ac_coefficients() -> None:
    # 10x9 aligned to 16x16 under mode 1, with non-zero AC coefficient in Y block 0.
    ac_blocks = [[(0, 20)], [], [], [], [], []]
    quant_y = [1, 1] + [0] * 62
    quant_c = [1] + [0] * 63
    data = _build_jbp1(
        10,
        9,
        fmt_flags=0x1800_0000,
        dc_values=[[0, 0, 0, 0, 0, 0]],
        ac_blocks=ac_blocks,
        quant_y=quant_y,
        quant_c=quant_c,
    )
    dec = SviuJbpDecoder()
    meta = dec.read_meta(BinaryReader(data))
    assert (meta.width, meta.height) == (10, 9)

    img = dec.decode(BinaryReader(data))
    assert (img.width, img.height, img.mode) == (10, 9, "RGB")
    assert len(img.pixels) == 10 * 9 * 3
    # Non-zero AC energy produces varying pixels across the first 8x8 block.
    assert img.pixels[:3] != img.pixels[21:24]

    png = encode_png(img)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    w, h, bit_depth, color_type = struct.unpack_from(">IIBB", png, 16)
    assert (w, h, bit_depth, color_type) == (10, 9, 8, 2)
