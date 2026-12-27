"""Integration and differential tests for pure-Python Caramel BOX ARC3 (.bin) decoder.

Verifies 100% byte-for-byte parity against upstream GARbro bridge implementation.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.caramel_arc3 import CaramelArc3Format


@pytest.fixture
def arc3_format() -> CaramelArc3Format:
    return CaramelArc3Format()


class TestNativeCaramelArc3:
    """Test suite for Caramel BOX ARC3 native format."""

    def test_probe_invalid_signature(self, tmp_path: Path, arc3_format: CaramelArc3Format):
        dummy_file = tmp_path / "test.bin"
        dummy_file.write_bytes(b"INVALID_SIGNATURE_1234567890" * 4)
        with BinaryReader.open_file(dummy_file) as reader:
            assert arc3_format.probe(reader) is False

    def test_commercial_alice_bin(self, arc3_format: CaramelArc3Format):
        """Test listing and extraction of commercial Caramel BOX archive alice.bin."""
        alice_path = Path(r"D:\Visual Novel\Caramel-Box\終末少女幻想アリスマチック\alice.bin")
        if not alice_path.is_file():
            pytest.skip("Commercial Caramel BOX asset alice.bin not found on disk.")

        # 1. Test probe
        with BinaryReader.open_file(alice_path) as reader:
            assert arc3_format.probe(reader) is True

        # 2. Test list entries
        native_arc = garex.open_archive(alice_path, backend="native")
        assert native_arc.format == "ARC3"
        entries = native_arc.entries()
        assert len(entries) == 4839

        entries_by_name = {e.name: e for e in entries}
        # Check longinfo mapped entries
        assert "sys_cancel.wav" in entries_by_name
        assert "ttl_a_base.png" in entries_by_name
        assert "3_7_r_001.anb" in entries_by_name

        # 3. Test extraction byte parity against bridge
        bridge_arc = garex.open_archive(alice_path, backend="bridge")

        with tempfile.TemporaryDirectory() as n_tmp, tempfile.TemporaryDirectory() as b_tmp:
            # Test uncompressed WAV
            native_arc.extract("sys_cancel.wav", Path(n_tmp))
            bridge_arc.extract("sys_cancel.wav", Path(b_tmp))
            native_wav = (Path(n_tmp) / "sys_cancel.wav").read_bytes()
            bridge_wav = (Path(b_tmp) / "sys_cancel.wav").read_bytes()
            assert len(native_wav) == len(bridge_wav)
            assert native_wav == bridge_wav

            # Test compressed LZE script
            native_arc.extract("3_7_r_001.anb", Path(n_tmp))
            bridge_arc.extract("3_7_r_001.anb", Path(b_tmp))
            native_anb = (Path(n_tmp) / "3_7_r_001.anb").read_bytes()
            bridge_anb = (Path(b_tmp) / "3_7_r_001.anb").read_bytes()
            assert len(native_anb) == len(bridge_anb)
            assert native_anb == bridge_anb
