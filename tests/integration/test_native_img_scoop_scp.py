"""Integration tests for the native Scoop SCP (SCPz) image decoder."""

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
from garex.backends.native.images.scoop_scp import ScoopScpDecoder
from garex.errors import CorruptArchiveError

_SCP_HEADER_KEY = 0x65641538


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


def _pack_scp(
    bmp: bytes,
    *,
    signature: bytes = b"SCPz",
    declared_size: int | None = None,
    use_lz: bool = True,
) -> bytes:
    """Compress a byte buffer into a Scoop SCPz stream matching Unpack()."""
    size = len(bmp) if declared_size is None else declared_size
    header = struct.pack("<4sI", signature, size ^ _SCP_HEADER_KEY)

    tokens: list[tuple[int, int, int, int]] = []  # (ctl, arg1, arg2, length)
    pos = 0
    n = len(bmp)
    while pos < n:
        best_len = 0
        best_dist = 0
        if use_lz and pos > 0:
            search_start = max(0, pos - 4096)
            max_match = min(272, n - pos)
            for src in range(pos - 1, search_start - 1, -1):
                match_len = 0
                while match_len < max_match and bmp[src + match_len] == bmp[pos + match_len]:
                    match_len += 1
                if match_len > best_len:
                    best_len = match_len
                    best_dist = pos - src
                    if best_len == max_match:
                        break
        if best_len >= 3:
            tokens.append((1, best_dist, best_len, 0))
            pos += best_len
        else:
            tokens.append((0, bmp[pos], 0, 0))
            pos += 1

    # Emit tokens in chunks of up to 31 per 32-bit control word with a stop-bit sentinel.
    out = bytearray(header)
    v = 0x7F
    x = 0
    idx = 0
    while idx < len(tokens):
        chunk = tokens[idx : idx + 31]
        idx += len(chunk)
        bits = 0
        for bit_pos, (ctl, _a1, _a2, _a3) in enumerate(chunk):
            if ctl:
                bits |= 1 << (31 - bit_pos)
        # Sentinel bit immediately after the last token bit.
        bits |= 1 << (31 - len(chunk))
        out += struct.pack("<I", bits)

        cur_bits = bits
        for ctl, arg1, arg2, _ in chunk:
            cur_bits = (cur_bits << 1) & 0xFFFFFFFF
            if ctl == 0:
                x = v
                raw = (v ^ arg1) & 0xFF
                v = arg1
                out.append(raw)
            else:
                dist, length = arg1, arg2
                raw_offset = dist - 1
                if length <= 17:
                    count_nibble = length - 2
                    target_z = (count_nibble << 12) | raw_offset
                    z = (target_z - (cur_bits & 0xFFFF)) & 0xFFFF
                    out += struct.pack("<H", z)
                else:
                    target_z = raw_offset
                    z = (target_z - (cur_bits & 0xFFFF)) & 0xFFFF
                    ext = ((length - 17) - x) & 0xFF
                    out += struct.pack("<HB", z, ext)

    return bytes(out)


def test_registration_and_metadata() -> None:
    decoder = get_native_image_decoder("SCP")
    assert decoder is not None
    assert isinstance(decoder, ScoopScpDecoder)
    assert decoder.tag == "SCP"
    assert decoder.extensions == ()
    assert decoder.aliases == ()


def test_probe_valid_and_invalid() -> None:
    decoder = ScoopScpDecoder()
    bmp = _make_bmp(1, 1, 24, b"\x00\x00\xFF\x00")
    valid = _pack_scp(bmp)

    assert decoder.probe(BinaryReader(valid)) is True
    assert isinstance(probe_native_image(BinaryReader(valid)), ScoopScpDecoder)

    assert decoder.probe(BinaryReader(b"SCPz")) is False
    assert decoder.probe(BinaryReader(b"SCPx" + b"\x00" * 16)) is False
    assert decoder.probe(BinaryReader(b"")) is False


def test_decode_24bpp_bottom_up_and_encode_png() -> None:
    # 2x2 image, stride = ((2*24+31)//32)*4 = 8 bytes (2 bytes padding per row)
    row_bottom = b"\xFF\x00\x00" + b"\x00\xFF\x00" + b"\x00\x00"
    row_top = b"\x00\x00\xFF" + b"\xFF\xFF\xFF" + b"\x00\x00"
    bmp = _make_bmp(2, 2, 24, row_bottom + row_top, top_down=False)
    data = _pack_scp(bmp)

    decoder = ScoopScpDecoder()
    reader = BinaryReader(data, name="sample24.scp")

    meta = decoder.read_meta(reader)
    assert meta.width == 2
    assert meta.height == 2
    assert meta.bpp == 24
    assert meta.format == "SCP"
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


def test_decode_overlapping_and_extended_lz_matches() -> None:
    # 16x4 solid blue 24-bpp BMP (stride = 48 bytes, 192 bytes of repeating pixel data)
    row = b"\xFF\x00\x00" * 16
    bmp = _make_bmp(16, 4, 24, row * 4, top_down=True)
    data = _pack_scp(bmp, use_lz=True)

    # Confirm LZ actually compressed the payload meaningfully
    assert len(data) < len(bmp)

    decoder = ScoopScpDecoder()
    decoded = decoder.decode(BinaryReader(data, name="solid.scp"))
    assert decoded.mode == "RGB"
    assert decoded.width == 16
    assert decoded.height == 4
    assert decoded.pixels == b"\x00\x00\xFF" * (16 * 4)


def test_decode_32bpp_top_down_with_alpha_and_bgrx() -> None:
    pixels_bgra = bytes([
        0, 0, 255, 128,
        255, 0, 0, 255,
    ])
    bmp = _make_bmp(2, 1, 32, pixels_bgra, top_down=True)
    decoded = ScoopScpDecoder().decode(BinaryReader(_pack_scp(bmp), name="alpha.scp"))
    assert decoded.mode == "RGBA"
    assert decoded.pixels == bytes([
        255, 0, 0, 128,
        0, 0, 255, 255,
    ])
    png_bytes = encode_png(decoded)
    assert png_bytes[25] == 6  # RGBA

    bgrx_bmp = _make_bmp(1, 1, 32, bytes([10, 20, 30, 0]), top_down=True)
    bgrx = ScoopScpDecoder().decode(BinaryReader(_pack_scp(bgrx_bmp), name="bgrx.scp"))
    assert bgrx.mode == "RGBA"
    assert bgrx.pixels == bytes([30, 20, 10, 255])


def test_decode_8bpp_paletted_and_16bpp_rgb565() -> None:
    palette = bytes([
        0, 0, 255, 0,
        255, 0, 0, 0,
    ])
    pal_bmp = _make_bmp(2, 2, 8, bytes([1, 0, 0, 0, 0, 1, 0, 0]), palette=palette)
    reader = BinaryReader(_pack_scp(pal_bmp), name="pal8.scp")
    decoder = ScoopScpDecoder()
    assert decoder.read_meta(reader).bpp == 8
    pal_decoded = decoder.decode(reader)
    assert pal_decoded.mode == "RGB"
    assert pal_decoded.pixels == bytes([
        255, 0, 0,  0, 0, 255,
        0, 0, 255,  255, 0, 0,
    ])

    masks = struct.pack("<III", 0xF800, 0x07E0, 0x001F)
    px16 = struct.pack("<HH", 0xF800, 0x07E0)
    bmp16 = _make_bmp(2, 1, 16, px16, top_down=True, compression=3, extra_header=masks)
    decoded16 = decoder.decode(BinaryReader(_pack_scp(bmp16), name="rgb565.scp"))
    assert decoded16.mode == "RGB"
    assert decoded16.pixels == bytes([255, 0, 0, 0, 255, 0])


def test_corrupt_backreference_offset_raises() -> None:
    # Single control word with ctl=1 (back-reference) at dst=0 -> src < 0.
    bits = 0xC0000000  # bit 31 = match token, bit 30 = sentinel
    # After shifting bit 31 out, bits = 0x80000000 -> low 16 bits = 0x0000
    # z = 0x1000 -> count = 1, raw_offset = 0 -> offset = -1 -> src = -1 < 0
    header = struct.pack("<4sI", b"SCPz", 64 ^ _SCP_HEADER_KEY)
    payload = struct.pack("<IH", bits, 0x1000)
    decoder = ScoopScpDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(header + payload, name="bad_offset.scp"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(header + payload, name="bad_offset.scp"))


@pytest.mark.parametrize(
    "bad_data",
    [
        b"",
        b"SCPz\x00\x00",  # truncated header
        _pack_scp(_make_bmp(1, 1, 24, b"\x00\x00\x00\x00"), signature=b"BAD!"),  # invalid sig
        struct.pack("<4sI", b"SCPz", 0 ^ _SCP_HEADER_KEY),  # zero declared length
        struct.pack("<4sI", b"SCPz", 10 ^ _SCP_HEADER_KEY),  # declared size < min BMP
        _pack_scp(b"XX" + b"\x00" * 52),  # invalid embedded BMP magic
        _pack_scp(_make_bmp(0, 2, 24, b"")),  # zero width
        _pack_scp(_make_bmp(2, 0, 24, b"")),  # zero height
        _pack_scp(_make_bmp(MAX_IMAGE_DIM + 1, 1, 24, b"")),  # exceeds MAX_IMAGE_DIM
        _pack_scp(_make_bmp(2, 2, 24, b"\x00" * 4)),  # truncated BMP pixel data
        _pack_scp(_make_bmp(1, 1, 12, b"\x00" * 4)),  # unsupported bpp
    ],
)
def test_corrupt_inputs_raise(bad_data: bytes) -> None:
    decoder = ScoopScpDecoder()
    with pytest.raises(CorruptArchiveError):
        decoder.read_meta(BinaryReader(bad_data, name="bad.scp"))
    with pytest.raises(CorruptArchiveError):
        decoder.decode(BinaryReader(bad_data, name="bad.scp"))
