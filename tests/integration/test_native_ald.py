"""Integration and differential tests for pure-Python AliceSoft System 3 ALD decoder & creator.

Verifies 100% byte-for-byte parity against upstream GARbro bridge implementation.
"""

from __future__ import annotations

import glob
import os
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.ald import AliceSoftAldFormat
from garex.errors import UnsupportedFormatError
from tools.difftest import difftest_archive


@pytest.fixture
def ald_format() -> AliceSoftAldFormat:
    return AliceSoftAldFormat()


class TestNativeAliceSoftAld:
    """Test suite for AliceSoft System 3 ALD native format."""

    def test_probe_invalid_trailer(self, tmp_path: Path, ald_format: AliceSoftAldFormat):
        dummy_file = tmp_path / "invalid.ald"
        dummy_file.write_bytes(b"INVALID_MAGIC_DATA_HERE_1234567890" * 4)

        with BinaryReader.open_file(dummy_file) as reader:
            assert not ald_format.probe(reader)

        backend = NativeBackend()
        assert backend.probe(dummy_file) is None

    def test_create_and_read_roundtrip(self, tmp_path: Path):
        """Test creating an ALD archive and verifying extraction with both native and bridge."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "script.txt").write_text("AliceSoft ALD test scenario line 1\nline 2", encoding="utf-8")
        (src_dir / "voice.wav").write_bytes(b"RIFF" + bytes(range(128)) * 8)
        sub_dir = src_dir / "cg"
        sub_dir.mkdir()
        (sub_dir / "event01.bmp").write_bytes(b"BM" + bytes(250))

        ald_path = tmp_path / "test_created.ald"

        # Create archive using native backend
        garex.create_archive(
            ald_path,
            ["script.txt", "voice.wav", "cg/event01.bmp"],
            base_dir=src_dir,
            format="ALD",
            backend="native",
        )

        assert ald_path.exists()
        assert ald_path.stat().st_size > 0

        # Read back with native backend
        native_arc = garex.open_archive(ald_path, backend="native")
        assert native_arc.format == "ALD"
        entries = {e.name: e for e in native_arc.entries()}
        assert "script.txt" in entries
        assert "voice.wav" in entries
        assert "cg/event01.bmp" in entries

        dest_native = tmp_path / "extracted_native"
        native_arc.extract_all(dest_native)
        assert (dest_native / "script.txt").read_text(encoding="utf-8") == "AliceSoft ALD test scenario line 1\nline 2"
        assert (dest_native / "voice.wav").read_bytes() == b"RIFF" + bytes(range(128)) * 8
        assert (dest_native / "cg" / "event01.bmp").read_bytes() == b"BM" + bytes(250)

        # Read back with bridge backend when available to ensure upstream GARbro compatibility
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is not None:
            bridge_arc = garex.open_archive(ald_path, backend="bridge")
            assert bridge_arc.format == "ALD"
            dest_bridge = tmp_path / "extracted_bridge"
            bridge_arc.extract_all(dest_bridge)
            assert (dest_bridge / "script.txt").read_text(encoding="utf-8") == "AliceSoft ALD test scenario line 1\nline 2"
            assert (dest_bridge / "voice.wav").read_bytes() == b"RIFF" + bytes(range(128)) * 8
            assert (dest_bridge / "cg" / "event01.bmp").read_bytes() == b"BM" + bytes(250)

    def test_real_commercial_ald_differential(self):
        """Test byte-for-byte SHA256 parity against upstream GARbro on commercial ALD archives."""
        sample_candidates = glob.glob(r"D:\Visual Novel\AliceSoft\*\*.ald") + glob.glob(r"D:\Visual Novel\Galzoo Island\*.ald")
        if not sample_candidates:
            pytest.skip("No real commercial AliceSoft ALD archives available on disk.")

        # Prefer compact archives like Rance01WA.ald (2.4 MB)
        target_alds = [p for p in sample_candidates if "wa" in os.path.basename(p).lower()]
        if not target_alds:
            target_alds = sample_candidates[:1]

        for ald_file in target_alds[:2]:
            assert difftest_archive(Path(ald_file)) is True

