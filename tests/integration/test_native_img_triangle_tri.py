"""Integration tests for the native Triangle TRI image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    MAX_IMAGE_DIM,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.backends.native.images.triangle_tri import TriangleTriDecoder
from garex.errors import CorruptArchiveError

_SIZE_XOR = 0x65641538


def _make_bmp(
    width: int,
    height: int,
    bpp: int,
    pixel_rows: bytes,
    *,
    palette: bytes = b"",
    top_down: bool = False,
    compression: int = 0,
    extra_header: bytes = b"",
) -> bytes:
    """Build a minimal valid Windows BITMAPINFOHEADER BMP byte buffer."""
    dib_size = 40
    pixel_offset = 14 + dib_size + len(extra_header) + len(palette)
    file_size = pixel_offset + len(pixel_rows)
    file_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, pixel_offset)
    signed_h = -height if top_down else height
    colors_used = (len(palette) // 4) if palette else 0
    info_header = struct.pack(
        "<IiiHHIIiiII",
        dib_size,
        width,
        signed_h,
        1,
        bpp,
        compression,
        len(pixel_rows),
        0,
        0,
        colors_used,
        0,
    )
    return file_header + info_header + extra_header + palette + pixel_rows


def _pack_tri_literals(payload: bytes, *, signature: bytes = b"TRIz", unpacked_size: int | None = None) -> bytes:
    """Encode payload using only literal tokens (all control bits 0)."""
    size = len(payload) if unpacked_size is None else unpacked_size
    out = bytearray(struct.pack("<4sI", signature, (size & 0xFFFFFFFF) ^ _SIZE_XOR))
    key = 0x7F
    idx = 0
    while idx < len(payload):
        # 31 zero control bits followed by sentinel bit 1 at LSB (bit 0).
        out.extend(struct.pack("<I", 0x00000001))
        chunk = payload[idx : idx + 31]
        for b in chunk:
            out.append(key ^ b)
            key = b
        idx += len(chunk)
    return bytes(out)


def _pack_tri_tokens(
    tokens: list[tuple],
    unpacked_size: int,
    *,
    signature: bytes = b"TRIz",
) -> bytes:
    """Encode a list of ('lit', byte) and ('lz', dist_back_1based, length) tokens.

    For ('lz', dist, length):
      - dist is 1..4096 (so offset_raw_low = dist - 1 in 0..4095)
      - length in 3..17 uses short count (length - 2 in 1..15)
      - length in 18..272 uses extended count (count_field=0, extra=(length - 17 - prev_key) & 0xFF)
    For ('end',): emits an LZ token with count_field=0 and extra=(-prev_key) & 0xFF.
    """
    out = bytearray(struct.pack("<4sI", signature, (unpacked_size & 0xFFFFFFFF) ^ _SIZE_XOR))
    key = 0x7F
    prev_key = 0
    dst = 0
    history = bytearray()
    idx = 0
    while idx < len(tokens):
        group = tokens[idx : idx + 31]
        # Build control word with MSB-first bits for each token, and sentinel 1 at bit 0.
        ctl_word = 1
        for i, tok in enumerate(group):
            if tok[0] != "lit":
                ctl_word |= 1 << (31 - i)
        out.extend(struct.pack("<I", ctl_word))
        ctl = ctl_word
        for tok in group:
            ctl = (ctl << 1) & 0xFFFFFFFF
            if tok[0] == "lit":
                val = tok[1] & 0xFF
                prev_key = key
                out.append(key ^ val)
                key = val
                history.append(val)
                dst += 1
            elif tok[0] == "lz":
                dist, length = tok[1], tok[2]
                assert 1 <= dist <= 4096
                if 3 <= length <= 17:
                    count_field = length - 2
                    target = ((count_field << 12) | (dist - 1)) & 0xFFFF
                    offset_raw = (target - ctl) & 0xFFFF
                    out.extend(struct.pack("<H", offset_raw))
                elif 18 <= length <= 272:
                    target = dist - 1
                    offset_raw = (target - ctl) & 0xFFFF
                    extra = ((length - 17) - prev_key) & 0xFF
                    out.extend(struct.pack("<HB", offset_raw, extra))
                else:
                    raise ValueError(f"Unsupported LZ length {length}")
                src = dst - dist
                for _ in range(length):
                    val = history[src]
                    history.append(val)
                    src += 1
                    dst += 1
            elif tok[0] == "end":
                target = 0
                offset_raw = (target - ctl) & 0xFFFF
                extra = (-prev_key) & 0xFF
                out.extend(struct.pack("<HB", offset_raw, extra))
                return bytes(out)
            else:
                raise ValueError(f"Unknown token {tok}")
        idx += len(group)
    return bytes(out)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("TRI")
    assert decoder is not None
    assert isinstance(decoder, TriangleTriDecoder)
    assert decoder.tag == "TRI"
    assert decoder.extensions == ("tri",)
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = TriangleTriDecoder()
    bmp = _make_bmp(1, 1, 24, b"\x00\x00\xFF\x00")
    valid = _pack_tri_literals(bmp)

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), TriangleTriDecoder)

    assert decoder.probe(BinaryReader(b"TRIz")) is False
    assert decoder.probe(BinaryReader(b"TRIx" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_decode_24bpp_bottom_up_and_encode_png() -> None:
    # 2x2 image, stride = ((2*24+31)//32)*4 = 8 bytes (2 bytes padding per row)
    row_bottom = b"\xFF\x00\x00" + b"\x00\xFF\x00" + b"\x00\x00"  # blue, green
    row_top = b"\x00\x00\xFF" + b"\xFF\xFF\xFF" + b"\x00\x00"     # red, white
    bmp = _make_bmp(2, 2, 24, row_bottom + row_top, top_down=False)
    data = _pack_tri_literals(bmp)

    decoder = TriangleTriDecoder()
    reader = BinaryReader(data, name="sample24.tri")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "TRI"
    assert meta.offset_x == 0
    assert meta.offset_y == 0

    decoded = decoder.decode(reader)
    assert decoded.width == 2
    assert decoded.height == 2
    assert decoded.mode == "RGB"
    assert decoded.pixels == bytes([
        255, 0, 0,    255, 255, 255,
        0, 0, 255,    0, 255, 0,
    ])

    png_bytes = encode_png(decoded)
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len, ihdr_type, png_w, png_h, bit_depth, color_type = struct.unpack(
        ">I4sIIBB", png_bytes[8:26]
    )
    assert ihdr_len == 13
    assert ihdr_type == b"IHDR"
    assert (png_w, png_h, bit_depth, color_type) == (2, 2, 8, 2)


def test_decode_lz_short_and_extended_overlapping_matches() -> None:
    # 8x1 24-bpp top-down BMP -> 24 bytes of pixel data (red repeated 8 times).
    pixel_row = b"\x00\x00\xFF" * 8
    bmp = _make_bmp(8, 1, 24, pixel_row, top_down=True)

    # Encode header as literals, first BGR triple as literals, then LZ overlapping copy of length 21.
    header_part = bmp[:54]
    tokens: list[tuple] = [("lit", b) for b in header_part]
    tokens.extend([("lit", 0x00), ("lit", 0x00), ("lit", 0xFF)])
    tokens.append(("lz", 3, 21))  # extended match: 21 >= 18, overlapping with dist=3
    tokens.append(("end",))

    data = _pack_tri_tokens(tokens, len(bmp))
    decoder = TriangleTriDecoder()
    decoded = decoder.decode(BinaryReader(data, name="lz_ext.tri"))
    assert decoded.width == 8
    assert decoded.height == 1
    assert decoded.mode == "RGB"
    assert decoded.pixels == b"\xFF\x00\x00" * 8


def test_decode_lz_short_match() -> None:
    # 4x1 24-bpp top-down BMP -> 12 bytes of pixel data (2 pixels repeated).
    pixel_row = b"\x11\x22\x33\x44\x55\x66" * 2
    bmp = _make_bmp(4, 1, 24, pixel_row, top_down=True)

    tokens: list[tuple] = [("lit", b) for b in bmp[: 54 + 6]]
    tokens.append(("lz", 6, 6))  # short match (count = 4)
    data = _pack_tri_tokens(tokens, len(bmp))

    decoder = TriangleTriDecoder()
    decoded = decoder.decode(BinaryReader(data, name="lz_short.tri"))
    assert decoded.mode == "RGB"
    assert decoded.pixels == b"\x33\x22\x11\x66\x55\x44" * 2


def test_decode_32bpp_top_down_and_bgrx() -> None:
    pixels_bgra = bytes([
        0, 0, 255, 128,
        255, 0, 0, 255,
    ])
    bmp = _make_bmp(2, 1, 32, pixels_bgra, top_down=True)
    decoded = TriangleTriDecoder().decode(BinaryReader(_pack_tri_literals(bmp), name="a.tri"))
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([255, 0, 0, 128, 0, 0, 255, 255])

    bmp_bgrx = _make_bmp(1, 1, 32, bytes([10, 20, 30, 0]), top_down=True)
    decoded_x = TriangleTriDecoder().decode(BinaryReader(_pack_tri_literals(bmp_bgrx), name="x.tri"))
    assert decoded_x.mode == "RGBA"
    assert decoded_x.pixels == bytes([30, 20, 10, 255])


def test_decode_8bpp_paletted_and_16bpp_rgb565() -> None:
    palette = bytes([0, 0, 255, 0, 255, 0, 0, 0])
    bmp8 = _make_bmp(2, 2, 8, bytes([1, 0, 0, 0, 0, 1, 0, 0]), palette=palette)
    dec = TriangleTriDecoder()
    reader8 = BinaryReader(_pack_tri_literals(bmp8), name="pal8.tri")
    assert dec.read_meta(reader8).bpp == 8
    assert dec.decode(reader8).pixels == bytes([255, 0, 0, 0, 0, 255, 0, 0, 255, 255, 0, 0])

    masks = struct.pack("<III", 0xF800, 0x07E0, 0x001F)
    bmp16 = _make_bmp(2, 1, 16, struct.pack("<HH", 0xF800, 0x07E0), top_down=True, compression=3, extra_header=masks)
    assert dec.decode(BinaryReader(_pack_tri_literals(bmp16), name="rgb565.tri")).pixels == bytes([
        255, 0, 0, 0, 255, 0,
    ])


def _make_invalid_backref_tri() -> bytes:
    """Emit an LZ token at dst=0 referencing before the start of the output buffer."""
    ctl_word = 0x80000001  # MSB=1 (LZ), LSB=1 (sentinel)
    ctl_shifted = (ctl_word << 1) & 0xFFFFFFFF
    target = (1 << 12) | 0  # count_field=1 (length 3), dist-1=0 (src = dst - 1 = -1)
    offset_raw = (target - ctl_shifted) & 0xFFFF
    return struct.pack("<4sIIH", b"TRIz", 64 ^ _SIZE_XOR, ctl_word, offset_raw)


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"TRIz\x00\x00",  # truncated header
        _pack_tri_literals(_make_bmp(1, 1, 24, b"\x00\x00\x00\x00"), signature=b"BAD!"),  # invalid sig
        struct.pack("<4sI", b"TRIz", 10 ^ _SIZE_XOR),  # unpacked_size < min BMP
        struct.pack("<4sI", b"TRIz", 0xFFFFFFFF ^ _SIZE_XOR),  # negative / huge unpacked_size
        struct.pack("<4sI", b"TRIz", 64 ^ _SIZE_XOR),  # truncated stream (missing control word)
        _make_invalid_backref_tri(),  # invalid LZ back-reference before start of buffer
        _pack_tri_literals(b"XX" + b"\x00" * 56),  # invalid embedded BMP magic
        _pack_tri_literals(_make_bmp(0, 2, 24, b"")),  # zero width
        _pack_tri_literals(_make_bmp(2, 0, 24, b"")),  # zero height
        _pack_tri_literals(_make_bmp(MAX_IMAGE_DIM + 1, 1, 24, b"")),  # exceeds MAX_IMAGE_DIM
        _pack_tri_literals(_make_bmp(2, 2, 24, b"\x00" * 4)),  # truncated BMP pixel data
        _pack_tri_literals(_make_bmp(1, 1, 12, b"\x00" * 4)),  # unsupported bpp
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = TriangleTriDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.tri"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.tri"))
