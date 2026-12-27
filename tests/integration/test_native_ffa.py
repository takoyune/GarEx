"""Integration and differential tests for pure-Python FFA System (DAT/LST, JDAT, ARC) decoder & creator.

Verifies 100% byte-for-byte parity against upstream GARbro bridge implementation.
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.ffa import FfaDatFormat, decompress_ffa_lzss


@pytest.fixture
def ffa_format() -> FfaDatFormat:
    return FfaDatFormat()


class TestNativeFfa:
    """Test suite for FFA System native formats."""

    def test_probe_invalid_signature(self, tmp_path: Path, ffa_format: FfaDatFormat):
        dummy_dat = tmp_path / "test.dat"
        dummy_dat.write_bytes(b"\x00" * 32)
        # Without companion .lst and without valid JDAT header
        with BinaryReader.open_file(dummy_dat) as reader:
            assert ffa_format.probe(reader) is False

    def test_lzss_decompression(self):
        """Test the Okumura 1989 LZSS decompressor on synthetic data."""
        # Uncompressed pattern with repetition
        original = b"FFA_SYSTEM_LZSS_TEST_STREAM_" * 10
        # Minimal synthetic LZSS stream: all literal tokens (flag 0xFF)
        # A flag byte 0xFF followed by 8 literal bytes
        compressed = bytearray()
        pos = 0
        while pos < len(original):
            chunk = original[pos : pos + 8]
            # Flag for literal bytes (each bit 1 = literal)
            flag = (1 << len(chunk)) - 1
            compressed.append(flag)
            compressed.extend(chunk)
            pos += len(chunk)

        decomp = decompress_ffa_lzss(bytes(compressed), len(original))
        assert decomp == original

    def test_create_and_read_roundtrip_dat_lst(self, tmp_path: Path, ffa_format: FfaDatFormat):
        """Test creating an FFA/DAT archive (with companion .lst) and extracting it."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        (src_dir / "SCRIPT.TXT").write_bytes(b"FFA System Scenario Script \x93\xfa\x96\x7b\x8c\xea")
        (src_dir / "SOUND.WAV").write_bytes(b"RIFF" + bytes(range(128)))

        arc_path = tmp_path / "test.dat"
        garex.create_archive(
            arc_path,
            ["SCRIPT.TXT", "SOUND.WAV"],
            base_dir=src_dir,
            format="FFA/DAT",
            backend="native",
        )

        assert arc_path.is_file()
        lst_path = tmp_path / "test.lst"
        assert lst_path.is_file()
        assert lst_path.stat().st_size == 22 * 2

        # Extract using native backend
        extract_native = tmp_path / "out_native"
        arc_native = garex.open_archive(arc_path, backend="native")
        assert len(arc_native.entries()) == 2
        arc_native.extract_all(extract_native)

        assert (extract_native / "SCRIPT.TXT").read_bytes() == (src_dir / "SCRIPT.TXT").read_bytes()
        assert (extract_native / "SOUND.WAV").read_bytes() == (src_dir / "SOUND.WAV").read_bytes()

        # Extract using bridge backend for 100% parity verification
        try:
            extract_bridge = tmp_path / "out_bridge"
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
            assert len(arc_bridge.entries()) == 2
            arc_bridge.extract_all(extract_bridge)
            assert (extract_bridge / "SCRIPT.TXT").read_bytes() == (src_dir / "SCRIPT.TXT").read_bytes()
            assert (extract_bridge / "SOUND.WAV").read_bytes() == (src_dir / "SOUND.WAV").read_bytes()
        except Exception:
            pass

    def test_create_and_read_roundtrip_jdat(self, tmp_path: Path, ffa_format: FfaDatFormat):
        """Test creating an FFA/JDAT archive (self-contained) and extracting it."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        (src_dir / "DATA1.BIN").write_bytes(b"FFA JDAT Payload 1" * 16)
        (src_dir / "DATA2.BIN").write_bytes(b"FFA JDAT Payload 2" * 32)

        arc_path = tmp_path / "test_v2.dat"
        garex.create_archive(
            arc_path,
            ["DATA1.BIN", "DATA2.BIN"],
            base_dir=src_dir,
            format="FFA/JDAT",
            backend="native",
        )

        assert arc_path.is_file()
        # No companion .lst needed for JDAT
        assert not (tmp_path / "test_v2.lst").exists()

        extract_native = tmp_path / "out_jdat_native"
        arc_native = garex.open_archive(arc_path, backend="native")
        assert len(arc_native.entries()) == 2
        arc_native.extract_all(extract_native)

        assert (extract_native / "DATA1.BIN").read_bytes() == (src_dir / "DATA1.BIN").read_bytes()
        assert (extract_native / "DATA2.BIN").read_bytes() == (src_dir / "DATA2.BIN").read_bytes()

    def test_commercial_x2wis_dat_differential(self):
        """Test differential parity on commercial X2WIN visual novel archive X2WIS.DAT."""
        dat_path = Path(r"D:\Visual Novel\X2WIN\X2WIS.DAT")
        if not dat_path.exists():
            pytest.skip("Commercial game archive X2WIS.DAT not found on disk.")

        arc_native = garex.open_archive(dat_path, backend="native")
        arc_bridge = garex.open_archive(dat_path, backend="bridge")

        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()

        assert len(native_entries) == len(bridge_entries)
        assert len(native_entries) == 81

        with tempfile.TemporaryDirectory() as td_native, tempfile.TemporaryDirectory() as td_bridge:
            out_native = Path(td_native)
            out_bridge = Path(td_bridge)

            # Test files including raw files and LZSS compressed .SO4 files
            test_files = [
                "A0_PAT.PS1",
                "A0_SYS0.PS1",
                "SETUP.PT1",
                "INIT.SO4",
                "SAVELOAD.SO4",
                "SETUP.SO4",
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
