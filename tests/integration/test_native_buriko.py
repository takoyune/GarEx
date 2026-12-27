"""Integration and differential tests for pure-Python BGI / Ethornell Buriko ARC (.arc) decoder & creator.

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
from garex.backends.native.formats.buriko import BurikoArcFormat
from garex.errors import UnsupportedFormatError
from tools.difftest import difftest_archive


@pytest.fixture
def buriko_format() -> BurikoArcFormat:
    return BurikoArcFormat()


class TestNativeBuriko:
    """Test suite for BGI / Ethornell Buriko ARC native format."""

    def test_probe_invalid_signature(self, tmp_path: Path, buriko_format: BurikoArcFormat):
        dummy_file = tmp_path / "invalid.arc"
        dummy_file.write_bytes(b"INVALID_SIGNATURE_DATA_1234567890" * 4)

        with BinaryReader.open_file(dummy_file) as reader:
            assert not buriko_format.probe(reader)

        backend = NativeBackend()
        assert backend.probe(dummy_file) is None

    def test_create_and_read_roundtrip(self, tmp_path: Path):
        """Test creating a Buriko ARC archive and verifying extraction with both native and bridge."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "script.txt").write_text("Ethornell Buriko script scenario data!", encoding="utf-8")
        (src_dir / "sound.wav").write_bytes(b"RIFF" + bytes(range(64)) * 8)
        sub_dir = src_dir / "data"
        sub_dir.mkdir()
        (sub_dir / "values.bin").write_bytes(bytes(range(256)))

        arc_path = tmp_path / "test_created.arc"

        # Create archive using native backend
        garex.create_archive(
            arc_path,
            ["script.txt", "sound.wav", "data/values.bin"],
            base_dir=src_dir,
            format="BURIKO ARC",
            backend="native",
        )

        assert arc_path.exists()
        assert arc_path.stat().st_size > 0

        # Read back with native backend
        native_arc = garex.open_archive(arc_path, backend="native")
        assert native_arc.format in ("BURIKO ARC", "BURIKO", "BURIKO_ARC")
        entries = {e.name: e for e in native_arc.entries()}
        assert "script.txt" in entries
        assert "sound.wav" in entries
        assert "values.bin" in entries or "data/values.bin" in entries

        dest_native = tmp_path / "extracted_native"
        native_arc.extract_all(dest_native)
        assert (dest_native / "script.txt").read_text(encoding="utf-8") == "Ethornell Buriko script scenario data!"
        assert (dest_native / "sound.wav").read_bytes() == b"RIFF" + bytes(range(64)) * 8

        # Read back with bridge backend when available to ensure upstream GARbro compatibility
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is not None:
            bridge_arc = garex.open_archive(arc_path, backend="bridge")
            assert bridge_arc.format == "BURIKO ARC"
            dest_bridge = tmp_path / "extracted_bridge"
            bridge_arc.extract_all(dest_bridge)
            assert (dest_bridge / "script.txt").read_text(encoding="utf-8") == "Ethornell Buriko script scenario data!"
            assert (dest_bridge / "sound.wav").read_bytes() == b"RIFF" + bytes(range(64)) * 8

    def test_real_commercial_buriko_differential(self):
        """Test byte-for-byte SHA256 parity against upstream GARbro on commercial Buriko archives."""
        sample_candidates = glob.glob(r"D:\Visual Novel\Lump OF sugar\autoload.arc") + glob.glob(r"D:\Visual Novel\Lump OF sugar\data01000.arc")
        if not sample_candidates:
            pytest.skip("No real commercial Buriko ARC archives available on disk.")

        for arc_file in sample_candidates:
            assert difftest_archive(Path(arc_file)) is True

