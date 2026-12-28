"""Integration tests for the pure-Python QLIE ARGB image decoder."""

from __future__ import annotations

import struct

import pytest

from garex.backends.native.binary import BinaryReader
from garex.backends.native.image_base import (
    DecodedImage,
    encode_png,
    get_native_image_decoder,
    probe_native_image,
)
from garex.errors import CorruptArchiveError, UnsupportedFormatError

_ARGB_MAGIC = b"ARGBSaveData1\x00"
_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _build_solid_baseline_jpeg(
    width: int,
    height: int,
    y_val: int,
    *,
    cb_val: int = 128,
    cr_val: int = 128,
    grayscale: bool = False,
) -> bytes:
    """Build a minimal valid baseline JPEG (SOF0) with solid color DC-only blocks.

    Uses a single-code Huffman table:
    - DC: code 0 (length 1) -> size 0 (delta 0, or size 8 for first DC)
      Actually: symbol 0 = code '0' (len 1), symbol 8 = code '10' (len 2).
    - AC: symbol 0x00 (EOB) = code '0' (len 1).
    """

    class _BitWriter:
        def __init__(self) -> None:
            self.bits: list[int] = []

        def write(self, val: int, count: int) -> None:
            for i in range(count - 1, -1, -1):
                self.bits.append((val >> i) & 1)

        def to_bytes(self) -> bytes:
            out = bytearray()
            while len(self.bits) % 8 != 0:
                self.bits.append(1)  # JPEG pad with 1s
            for i in range(0, len(self.bits), 8):
                b = 0
                for j in range(8):
                    b = (b << 1) | self.bits[i + j]
                out.append(b)
                if b == 0xFF:
                    out.append(0x00)  # byte stuffing
            return bytes(out)

    def _encode_dc(target: int, prev: int) -> tuple[int, int, int]:
        diff = target - prev
        if diff == 0:
            return 0, 0, 0
        size = abs(diff).bit_length()
        if diff > 0:
            return size, diff, size
        return size, diff + (1 << size) - 1, size

    # All-1 quantization table so DC coefficient maps directly.
    dqt_data = bytes([0x00]) + bytes([1] * 64)
    dqt = b"\xff\xdb" + struct.pack(">H", len(dqt_data) + 2) + dqt_data

    # DC Huffman table: 1-bit -> [0], 2-bit -> [8] (wait: cover sizes 0..8 cleanly)
    # Use fixed 4-bit codes for symbols 0..8: 9 symbols at bit length 4.
    dc_counts = bytes([0, 0, 0, 9] + [0] * 12)
    dc_symbols = bytes(range(9))
    dht_dc_data = bytes([0x00]) + dc_counts + dc_symbols
    dht_dc = b"\xff\xc4" + struct.pack(">H", len(dht_dc_data) + 2) + dht_dc_data

    # AC Huffman table: 1-bit -> [0x00 (EOB)]
    ac_counts = bytes([1] + [0] * 15)
    ac_symbols = bytes([0x00])
    dht_ac_data = bytes([0x10]) + ac_counts + ac_symbols
    dht_ac = b"\xff\xc4" + struct.pack(">H", len(dht_ac_data) + 2) + dht_ac_data

    ncomp = 1 if grayscale else 3
    sof_body = struct.pack(">BHHB", 8, height, width, ncomp)
    for cid in range(1, ncomp + 1):
        sof_body += bytes([cid, 0x11, 0x00])  # 1x1 sampling, qt 0
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof_body) + 2) + sof_body

    sos_body = bytes([ncomp])
    for cid in range(1, ncomp + 1):
        sos_body += bytes([cid, 0x00])  # dc tbl 0, ac tbl 0
    sos_body += bytes([0x00, 0x3F, 0x00])
    sos = b"\xff\xda" + struct.pack(">H", len(sos_body) + 2) + sos_body

    # In 8x8 IDCT, basis[0][x] = 1/(2*sqrt(2)), so DC * (1/8) = level shift offset.
    # For constant value V across an 8x8 block: DC = (V - 128) * 8.
    # Wait: use quant value 8 so we can store small integers (V - 128) directly!
    dqt_data = bytes([0x00]) + bytes([8] * 64)
    dqt = b"\xff\xdb" + struct.pack(">H", len(dqt_data) + 2) + dqt_data

    bw = _BitWriter()
    mcus_x = (width + 7) // 8
    mcus_y = (height + 7) // 8
    targets = [y_val - 128] if grayscale else [y_val - 128, cb_val - 128, cr_val - 128]
    preds = [0] * ncomp

    for _ in range(mcus_y * mcus_x):
        for c in range(ncomp):
            size, bits, nbits = _encode_dc(targets[c], preds[c])
            preds[c] = targets[c]
            # 4-bit code for symbol `size` is simply `size` (0..8)
            bw.write(size, 4)
            if nbits > 0:
                bw.write(bits, nbits)
            # AC EOB: 1-bit code 0
            bw.write(0, 1)

    return b"\xff\xd8" + dqt + dht_dc + dht_ac + sof0 + sos + bw.to_bytes() + b"\xff\xd9"


def _build_argb(
    jpeg_bytes: bytes,
    mask_bytes: bytes,
    *,
    magic: bytes = _ARGB_MAGIC,
    reserved: bytes = b"\x00\x00",
    version: int = 3,
    image_size_override: int | None = None,
    mask_size_override: int | None = None,
) -> bytes:
    img_len = len(jpeg_bytes) if image_size_override is None else image_size_override
    msk_len = len(mask_bytes) if mask_size_override is None else mask_size_override
    header = magic + reserved + bytes([version]) + struct.pack("<II", img_len, msk_len)
    return header + jpeg_bytes + mask_bytes


class TestQlieArgbRegistration:
    def test_registered_and_discoverable(self) -> None:
        dec = get_native_image_decoder("ARGB")
        assert dec is not None
        assert dec.tag == "ARGB"
        assert dec.kind == "image"
        assert dec.extensions == ()
        assert dec.aliases == ()

    def test_case_insensitive_lookup(self) -> None:
        assert get_native_image_decoder("argb") is get_native_image_decoder("ARGB")


class TestQlieArgbProbeAndValidation:
    def test_probe_accepts_valid_argb(self) -> None:
        jpeg = _build_solid_baseline_jpeg(2, 2, 200)
        mask = encode_png(DecodedImage(width=2, height=2, mode="L", pixels=b"\xff\x80\x40\x00"))
        data = _build_argb(jpeg, mask)
        dec = get_native_image_decoder("ARGB")
        assert dec is not None
        assert dec.probe(BinaryReader(data)) is True
        assert probe_native_image(BinaryReader(data)) is dec

    def test_probe_rejects_short_or_wrong_header(self) -> None:
        dec = get_native_image_decoder("ARGB")
        assert dec is not None
        assert dec.probe(BinaryReader(b"ARGBSaveData1\x00")) is False
        assert dec.probe(BinaryReader(b"BAD!")) is False
        wrong_ver = _build_argb(b"jpeg", b"mask", version=2)
        assert dec.probe(BinaryReader(wrong_ver)) is False

    def test_invalid_signature_raises(self) -> None:
        dec = get_native_image_decoder("ARGB")
        assert dec is not None
        bad_magic = _build_argb(b"\xff\xd8\xff\xd9", _PNG_SIG, magic=b"XXXXSaveData1\x00")
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_magic))
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(bad_magic))

        bad_ver = _build_argb(b"\xff\xd8\xff\xd9", _PNG_SIG, version=4)
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_ver))

        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(b"ARGB"))

    def test_corrupt_bounds_and_dims_raise(self) -> None:
        dec = get_native_image_decoder("ARGB")
        assert dec is not None
        jpeg = _build_solid_baseline_jpeg(2, 2, 128)
        mask = encode_png(DecodedImage(width=2, height=2, mode="L", pixels=b"\xff" * 4))

        # Zero image or mask length
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(_build_argb(jpeg, mask, image_size_override=0)))
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(_build_argb(jpeg, mask, mask_size_override=0)))

        # Lengths exceeding stream
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(_build_argb(jpeg, mask, image_size_override=len(jpeg) + 100)))
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(_build_argb(jpeg, mask, mask_size_override=len(mask) + 100)))

        # Zero/excessive dimensions inside JPEG SOF0
        bad_zero_dim = _build_argb(_build_solid_baseline_jpeg(0, 2, 128), mask)
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_zero_dim))

        bad_huge_dim = _build_argb(_build_solid_baseline_jpeg(32768, 2, 128), mask)
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_huge_dim))

        # Invalid JPEG signature
        bad_jpeg = _build_argb(b"NOT_A_JPEG_DATA", mask)
        with pytest.raises(CorruptArchiveError):
            dec.read_meta(BinaryReader(bad_jpeg))
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(bad_jpeg))

        # Invalid PNG mask signature
        bad_mask = _build_argb(jpeg, b"NOT_A_PNG_DATA_AT_ALL")
        with pytest.raises(CorruptArchiveError):
            dec.decode(BinaryReader(bad_mask))

        # Mismatched JPEG vs mask dimensions
        wrong_mask = encode_png(DecodedImage(width=3, height=2, mode="L", pixels=b"\xff" * 6))
        with pytest.raises(CorruptArchiveError, match="mismatch"):
            dec.decode(BinaryReader(_build_argb(jpeg, wrong_mask)))

        # Unsupported progressive JPEG (SOF2)
        sof2_jpeg = b"\xff\xd8\xff\xc2\x00\x0b\x08\x00\x02\x00\x02\x01\x01\x11\x00\xff\xd9"
        with pytest.raises(UnsupportedFormatError):
            dec.decode(BinaryReader(_build_argb(sof2_jpeg, mask)))


class TestQlieArgbDecodeAndEncode:
    def test_read_meta_decode_and_encode_png_color_jpeg_with_l_mask(self) -> None:
        # Neutral gray Y=200, Cb=128, Cr=128 -> R=G=B=200
        jpeg = _build_solid_baseline_jpeg(2, 2, 200, cb_val=128, cr_val=128)
        alpha = bytes([255, 128, 64, 0])
        mask = encode_png(DecodedImage(width=2, height=2, mode="L", pixels=alpha))
        data = _build_argb(jpeg, mask)

        dec = get_native_image_decoder("ARGB")
        assert dec is not None

        meta = dec.read_meta(BinaryReader(data))
        assert meta.width == 2
        assert meta.height == 2
        assert meta.bpp == 32
        assert meta.format == "ARGB"

        decoded = dec.decode(BinaryReader(data))
        assert decoded.width == 2
        assert decoded.height == 2
        assert decoded.mode == "RGBA"
        for i in range(4):
            r, g, b, a = decoded.pixels[i * 4 : i * 4 + 4]
            assert (r, g, b) == (200, 200, 200)
            assert a == alpha[i]

        png_out = encode_png(decoded)
        assert png_out.startswith(_PNG_SIG)
        assert len(png_out) > 0

    def test_decode_grayscale_jpeg_with_rgb_mask(self) -> None:
        jpeg = _build_solid_baseline_jpeg(2, 1, 100, grayscale=True)
        # RGB mask with identical R=G=B values -> luminance equals that value
        mask = encode_png(
            DecodedImage(width=2, height=1, mode="RGB", pixels=bytes([0x20, 0x20, 0x20, 0xE0, 0xE0, 0xE0]))
        )
        data = _build_argb(jpeg, mask)

        dec = get_native_image_decoder("ARGB")
        assert dec is not None
        decoded = dec.decode(BinaryReader(data))
        assert decoded.width == 2
        assert decoded.height == 1
        assert decoded.mode == "RGBA"
        assert decoded.pixels == bytes([
            100, 100, 100, 0x20,
            100, 100, 100, 0xE0,
        ])
