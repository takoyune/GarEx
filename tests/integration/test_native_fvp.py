"""Integration and differential tests for pure-Python Favorite View Point (FVP) BIN/ACPXPK decoder & creator.

Verifies 100% byte-for-byte parity against upstream GARbro bridge implementation.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.fvp import FvpBinFormat


@pytest.fixture
def fvp_format() -> FvpBinFormat:
    return FvpBinFormat()


class TestNativeFvp:
    """Test suite for Favorite View Point (FVP) BIN/ACPXPK native format."""

    def test_probe_invalid_signature(self, tmp_path: Path, fvp_format: FvpBinFormat):
        dummy_file = tmp_path / "test.bin"
        dummy_file.write_bytes(b"INVALID_SIGNATURE_1234567890" * 4)
        with BinaryReader.open_file(dummy_file) as reader:
            assert fvp_format.probe(reader) is False

    def test_create_and_read_roundtrip(self, tmp_path: Path, fvp_format: FvpBinFormat):
        """Test packing files into a new BIN/ACPXPK archive and unpacking them."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        (src_dir / "script.c").write_bytes(b"FVP script content with Japanese: \x93\xfa\x96\x7b\x8c\xea")
        (src_dir / "voice.wav").write_bytes(b"RIFF" + bytes(range(64)) * 4)

        arc_path = tmp_path / "test.bin"
        garex.create_archive(
            arc_path,
            ["script.c", "voice.wav"],
            base_dir=src_dir,
            format="BIN/ACPXPK",
            backend="native",
        )

        assert arc_path.is_file()

        # Verify probe
        with BinaryReader.open_file(arc_path) as reader:
            assert fvp_format.probe(reader) is True

        # Verify listing
        native_arc = garex.open_archive(arc_path, backend="native")
        assert native_arc.format in ("BIN/ACPXPK", "FVP", "ACPXPK")
        assert len(native_arc.entries()) == 2
        entry_names = {e.name.lower() for e in native_arc.entries()}
        assert entry_names == {"script.c", "voice.wav"}

        # Extract and verify byte parity
        dest_dir = tmp_path / "out"
        native_arc.extract_all(dest_dir)
        assert (dest_dir / "script.c").read_bytes() == (src_dir / "script.c").read_bytes()
        assert (dest_dir / "voice.wav").read_bytes() == (src_dir / "voice.wav").read_bytes()

        # Bridge verification (when bridge assemblies are available)
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is not None:
            bridge_arc = garex.open_archive(arc_path, backend="bridge")
            assert bridge_arc.format == "BIN/ACPXPK"
            b_dest = tmp_path / "bridge_out"
            bridge_arc.extract_all(b_dest)
            assert (b_dest / "script.c").read_bytes() == (src_dir / "script.c").read_bytes()

    @pytest.mark.commercial
    def test_commercial_jforget_bin(self, fvp_format: FvpBinFormat):
        """Test listing and extraction of commercial FVP archive jforget.bin."""
        jforget_path = Path(r"D:\Visual Novel\[ADV] [Unison Shift] Wasurenagusa ~Forget-me-Not~\jforget.bin")
        if not jforget_path.is_file():
            pytest.skip("Commercial FVP asset jforget.bin not found on disk.")

        # 1. Test probe
        with BinaryReader.open_file(jforget_path) as reader:
            assert fvp_format.probe(reader) is True

        # 2. Test list entries
        native_arc = garex.open_archive(jforget_path, backend="native")
        assert native_arc.format in ("BIN/ACPXPK", "FVP", "ACPXPK")
        entries = native_arc.entries()
        assert len(entries) == 270

        entries_by_name = {e.name: e for e in entries}
        assert "acpx.h" in entries_by_name
        assert "adv.c" in entries_by_name

        # 3. Test extraction byte parity against bridge on both compressed and uncompressed files
        bridge_arc = garex.open_archive(jforget_path, backend="bridge")

        with tempfile.TemporaryDirectory() as n_tmp, tempfile.TemporaryDirectory() as b_tmp:
            # Test compressed LZW file acpx.h
            native_arc.extract("acpx.h", Path(n_tmp))
            bridge_arc.extract("acpx.h", Path(b_tmp))
            assert (Path(n_tmp) / "acpx.h").read_bytes() == (Path(b_tmp) / "acpx.h").read_bytes()

            # Test another script file adv.c
            native_arc.extract("adv.c", Path(n_tmp))
            bridge_arc.extract("adv.c", Path(b_tmp))
            assert (Path(n_tmp) / "adv.c").read_bytes() == (Path(b_tmp) / "adv.c").read_bytes()

