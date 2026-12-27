"""Integration and differential tests for pure-Python NEKOPACK4 decoder & creator.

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
from garex.backends.native.formats.nekopack4 import NekoSdkPakFormat
from garex.errors import UnsupportedFormatError
from tools.difftest import difftest_archive


@pytest.fixture
def nekopack_format() -> NekoSdkPakFormat:
    return NekoSdkPakFormat()


class TestNativeNekoPack4:
    """Test suite for NekoSDK NEKOPACK4 native format."""

    def test_probe_invalid_magic(self, tmp_path: Path, nekopack_format: NekoSdkPakFormat):
        dummy_file = tmp_path / "invalid.pak"
        dummy_file.write_bytes(b"INVALID_MAGIC_DATA_HERE_1234567890")

        with BinaryReader.open_file(dummy_file) as reader:
            assert not nekopack_format.probe(reader)

        backend = NativeBackend()
        assert backend.probe(dummy_file) is None

    def test_create_and_read_roundtrip(self, tmp_path: Path):
        """Test creating an archive using native format and reading it with both native & bridge."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "file1.txt").write_text("Hello from NekoSDK native test!", encoding="utf-8")
        (src_dir / "data.bin").write_bytes(bytes(range(256)) * 4)
        sub_dir = src_dir / "subdir"
        sub_dir.mkdir()
        (sub_dir / "nested.txt").write_text("Nested file content", encoding="utf-8")

        pak_path = tmp_path / "test_created.pak"

        # Create archive using native backend
        garex.create_archive(
            pak_path,
            ["file1.txt", "data.bin", "subdir/nested.txt"],
            base_dir=src_dir,
            format="NEKOPACK/4",
            backend="native",
        )

        assert pak_path.exists()
        assert pak_path.stat().st_size > 0

        # Read back with native backend
        native_arc = garex.open_archive(pak_path, backend="native")
        assert native_arc.format in ("NEKOPACK/4", "NEKOPACK4")
        entries = {e.name: e for e in native_arc.entries()}
        assert "file1.txt" in entries
        assert "data.bin" in entries
        assert "subdir/nested.txt" in entries

        dest_native = tmp_path / "extracted_native"
        native_arc.extract_all(dest_native)
        assert (dest_native / "file1.txt").read_text(encoding="utf-8") == "Hello from NekoSDK native test!"
        assert (dest_native / "data.bin").read_bytes() == bytes(range(256)) * 4
        assert (dest_native / "subdir" / "nested.txt").read_text(encoding="utf-8") == "Nested file content"

        # Read back with bridge backend when available to ensure full upstream cross-compatibility
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is not None:
            bridge_arc = garex.open_archive(pak_path, backend="bridge")
            assert bridge_arc.format == "NEKOPACK/4"
            dest_bridge = tmp_path / "extracted_bridge"
            bridge_arc.extract_all(dest_bridge)
            assert (dest_bridge / "file1.txt").read_text(encoding="utf-8") == "Hello from NekoSDK native test!"
            assert (dest_bridge / "data.bin").read_bytes() == bytes(range(256)) * 4
            assert (dest_bridge / "subdir" / "nested.txt").read_text(encoding="utf-8") == "Nested file content"

    def test_real_commercial_waffle_differential(self):
        """Test byte-for-byte SHA256 parity against upstream GARbro on commercial archives."""
        sample_candidates = glob.glob(r"D:\Visual Novel\WAFFLE\*\*.pak")
        if not sample_candidates:
            pytest.skip("No real commercial Waffle NEKOPACK4 archives available on disk.")

        # Test on BGM.pak or cfg.pak (compact and fast)
        target_paks = [p for p in sample_candidates if any(k in os.path.basename(p).lower() for k in ("bgm", "cfg", "sys"))]
        if not target_paks:
            target_paks = sample_candidates[:2]

        for pak_file in target_paks[:2]:
            assert difftest_archive(Path(pak_file)) is True
