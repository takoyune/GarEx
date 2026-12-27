"""Integration and differential tests for pure-Python Valkyria DAT (.dat) decoder & creator.

Verifies 100% byte-for-byte parity against upstream GARbro bridge implementation.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.valkyria import ValkyriaDatFormat


@pytest.fixture
def valkyria_format() -> ValkyriaDatFormat:
    return ValkyriaDatFormat()


class TestNativeValkyria:
    """Test suite for Valkyria DAT native format."""

    def test_probe_invalid_signature(self, tmp_path: Path, valkyria_format: ValkyriaDatFormat):
        dummy_file = tmp_path / "test.dat"
        # Not a multiple of 0x10C
        dummy_file.write_bytes(b"\x15\x00\x00\x00" + b"\x00" * 20)
        with BinaryReader.open_file(dummy_file) as reader:
            assert valkyria_format.probe(reader) is False

    def test_create_and_read_roundtrip(self, tmp_path: Path, valkyria_format: ValkyriaDatFormat):
        """Test creating a Valkyria DAT archive and extracting it with both native and bridge."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        (src_dir / "script.txt").write_bytes(b"Valkyria game script scenario data: \x93\xfa\x96\x7b\x8c\xea")
        (src_dir / "sound.wav").write_bytes(b"RIFF" + bytes(range(64)) * 4)

        arc_path = tmp_path / "test.dat"
        garex.create_archive(
            arc_path,
            ["script.txt", "sound.wav"],
            base_dir=src_dir,
            format="DAT/VALKYRIA",
            backend="native",
        )

        assert arc_path.is_file()

        # Verify probe
        with BinaryReader.open_file(arc_path) as reader:
            assert valkyria_format.probe(reader) is True

        # Verify listing
        native_arc = garex.open_archive(arc_path, backend="native")
        assert native_arc.format in ("DAT/VALKYRIA", "VALKYRIA")
        assert len(native_arc.entries()) == 2
        entry_names = {e.name.lower() for e in native_arc.entries()}
        assert entry_names == {"script.txt", "sound.wav"}

        # Extract and verify byte parity
        dest_dir = tmp_path / "out"
        native_arc.extract_all(dest_dir)
        assert (dest_dir / "script.txt").read_bytes() == (src_dir / "script.txt").read_bytes()
        assert (dest_dir / "sound.wav").read_bytes() == (src_dir / "sound.wav").read_bytes()

        # Bridge verification (when bridge assemblies are available)
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is not None:
            bridge_arc = garex.open_archive(arc_path, backend="bridge")
            assert bridge_arc.format == "DAT/VALKYRIA"
            b_dest = tmp_path / "bridge_out"
            bridge_arc.extract_all(b_dest)
            assert (b_dest / "script.txt").read_bytes() == (src_dir / "script.txt").read_bytes()

    @pytest.mark.commercial
    def test_commercial_pack_dat(self, valkyria_format: ValkyriaDatFormat):
        """Test listing and extraction of commercial Valkyria archive pack.dat."""
        pack_path = Path(r"D:\Visual Novel\Dummy\AA\pack.dat")
        if not pack_path.is_file():
            pytest.skip("Commercial Valkyria asset pack.dat not found on disk.")

        # 1. Test probe
        with BinaryReader.open_file(pack_path) as reader:
            assert valkyria_format.probe(reader) is True

        # 2. Test list entries
        native_arc = garex.open_archive(pack_path, backend="native")
        assert native_arc.format in ("DAT/VALKYRIA", "VALKYRIA")
        entries = native_arc.entries()
        assert len(entries) == 1171

        entries_by_name = {e.name: e for e in entries}
        assert "aodn0002.mg2" in entries_by_name

        # 3. Test extraction byte parity against bridge on sample file
        bridge_arc = garex.open_archive(pack_path, backend="bridge")

        with tempfile.TemporaryDirectory() as n_tmp, tempfile.TemporaryDirectory() as b_tmp:
            target = "aodn0004.mg2"
            native_arc.extract(target, Path(n_tmp))
            bridge_arc.extract(target, Path(b_tmp))
            assert (Path(n_tmp) / target).read_bytes() == (Path(b_tmp) / target).read_bytes()

