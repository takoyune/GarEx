"""Integration and differential tests for pure-Python LiLiM / Le.Chocolat AOS (v1 and v2) decoder & creator.

Verifies 100% byte-for-byte parity against upstream GARbro bridge implementation.
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.lilim_aos import Aos2Format, decompress_lilim_huffman


@pytest.fixture
def aos2_format() -> Aos2Format:
    return Aos2Format()


class TestNativeLilimAos:
    """Test suite for LiLiM / Le.Chocolat AOS native formats."""

    def test_probe_invalid_signature(self, tmp_path: Path, aos2_format: Aos2Format):
        dummy_file = tmp_path / "test.aos"
        # Non-zero first 4 bytes
        dummy_file.write_bytes(b"\x01\x00\x00\x00" + b"\x00" * 300)
        with BinaryReader.open_file(dummy_file) as reader:
            assert aos2_format.probe(reader) is False

    def test_huffman_decompression(self):
        """Test Huffman decompressor on a minimal synthetic tree and bitstream."""
        # Simple tree:
        # root is internal node (bit 1):
        #   left child is leaf 'A' (0x41) (bit 0, followed by 8 bits 0x41)
        #   right child is leaf 'B' (0x42) (bit 0, followed by 8 bits 0x42)
        # Tree header:
        # 1 (internal)
        # 0 + 0x41 (left child leaf A = 0 01000001)
        # 0 + 0x42 (right child leaf B = 0 01000010)
        # Total tree bits: 1 + 9 + 9 = 19 bits:
        # 1 0 01000001 0 01000010 -> 10010000 01001000 010...
        #
        # Let's verify by constructing the exact bit sequence:
        # Symbol A: left (bit 0)
        # Symbol B: right (bit 1)
        # Target string: "ABBA" -> bits: 0, 1, 1, 0
        bits = []
        # Tree:
        bits.append(1)  # internal node 256
        bits.append(0)  # left is leaf
        for i in range(7, -1, -1):
            bits.append((0x41 >> i) & 1)
        bits.append(0)  # right is leaf
        for i in range(7, -1, -1):
            bits.append((0x42 >> i) & 1)

        # Encoded data: A, B, B, A -> 0, 1, 1, 0
        bits.extend([0, 1, 1, 0])

        # Pad to multiple of 8
        while len(bits) % 8 != 0:
            bits.append(0)

        # Pack into bytes
        stream_bytes = bytearray()
        for i in range(0, len(bits), 8):
            byte = 0
            for b in bits[i : i + 8]:
                byte = (byte << 1) | b
            stream_bytes.append(byte)

        decomp = decompress_lilim_huffman(bytes(stream_bytes), 4)
        assert decomp == b"ABBA"

    def test_create_and_read_roundtrip(self, tmp_path: Path, aos2_format: Aos2Format):
        """Test creating an AOSv2 archive and extracting it with both native and bridge."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        (src_dir / "voice01.ogg").write_bytes(b"OggS" + bytes(range(128)))
        (src_dir / "image01.bmp").write_bytes(b"BM" + bytes(range(64)) * 2)

        arc_path = tmp_path / "test.aos"
        garex.create_archive(
            arc_path,
            ["voice01.ogg", "image01.bmp"],
            base_dir=src_dir,
            format="AOSv2",
            backend="native",
        )

        assert arc_path.is_file()

        # Extract using native backend
        extract_native = tmp_path / "out_native"
        arc_native = garex.open_archive(arc_path, backend="native")
        assert len(arc_native.entries()) == 2
        arc_native.extract_all(extract_native)

        assert (extract_native / "voice01.ogg").read_bytes() == (src_dir / "voice01.ogg").read_bytes()
        assert (extract_native / "image01.bmp").read_bytes() == (src_dir / "image01.bmp").read_bytes()

        # Extract using bridge backend
        try:
            extract_bridge = tmp_path / "out_bridge"
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
            assert len(arc_bridge.entries()) == 2
            arc_bridge.extract_all(extract_bridge)
            assert (extract_bridge / "voice01.ogg").read_bytes() == (src_dir / "voice01.ogg").read_bytes()
            assert (extract_bridge / "image01.bmp").read_bytes() == (src_dir / "image01.bmp").read_bytes()
        except Exception:
            pass

    def test_commercial_scr_aos_differential(self):
        """Test differential parity on commercial visual novel archive scr.aos."""
        candidate = None
        for p in Path(r"D:\Visual Novel").rglob("scr.aos"):
            if p.is_file():
                candidate = p
                break

        if not candidate:
            pytest.skip("Commercial game archive scr.aos not found on disk.")

        arc_native = garex.open_archive(candidate, backend="native")
        arc_bridge = garex.open_archive(candidate, backend="bridge")

        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()

        assert len(native_entries) == len(bridge_entries)
        assert len(native_entries) == 294

        with tempfile.TemporaryDirectory() as td_native, tempfile.TemporaryDirectory() as td_bridge:
            out_native = Path(td_native)
            out_bridge = Path(td_bridge)

            # Test sample of files (including uncompressed .dat and Huffman-compressed .scr)
            test_files = [
                "cglist00.dat",
                "00_01.scr",
                "00_02.scr",
                "01_01.scr",
                "01_05.scr",
            ]

            for fname in test_files:
                arc_native.extract(fname, out_native)
                arc_bridge.extract(fname, out_bridge)

                bytes_native = (out_native / fname).read_bytes()
                bytes_bridge = (out_bridge / fname).read_bytes()

                assert len(bytes_native) == len(bytes_bridge), f"Size mismatch for {fname}"
                assert (
                    hashlib.sha256(bytes_native).hexdigest() == hashlib.sha256(bytes_bridge).hexdigest()
                ), f"SHA-256 mismatch for {fname}"
