"""Integration and differential tests for pure-Python Will Co. ARC (.arc) decoder & creator.

Verifies 100% byte-for-byte parity against upstream GARbro bridge implementation.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.will import WillArcFormat
from tools.difftest import difftest_archive


@pytest.fixture
def will_format() -> WillArcFormat:
    return WillArcFormat()


class TestNativeWill:
    """Test suite for Will Co. ARC native format."""

    def test_probe_invalid_signature(self, tmp_path: Path, will_format: WillArcFormat):
        dummy_file = tmp_path / "test.arc"
        # Zero extensions count is invalid
        dummy_file.write_bytes(b"\x00\x00\x00\x00\x00\x00\x00\x00")
        with BinaryReader.open_file(dummy_file) as reader:
            assert will_format.probe(reader) is False

    def test_synthetic_roundtrip_creation_and_extraction(self, tmp_path: Path, will_format: WillArcFormat):
        """Test packing files into a new ARC/Will archive and unpacking them with script decoding."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        # Script file that should undergo ROL2 encoding and ROR2 decoding
        script_content = b"This is a Will Co. scenario script file with Japanese text: \x93\xfa\x96\x7b\x8c\xea"
        (src_dir / "scene01.wsc").write_bytes(script_content)

        # Audio file that should remain raw verbatim
        audio_content = b"OggS\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00dummy ogg audio stream"
        (src_dir / "bgm01.ogg").write_bytes(audio_content)

        arc_path = tmp_path / "test.arc"
        garex.create_archive(
            arc_path,
            ["scene01.wsc", "bgm01.ogg"],
            base_dir=src_dir,
            format="ARC/Will",
            backend="native",
        )

        assert arc_path.is_file()

        # Verify archive probe
        with BinaryReader.open_file(arc_path) as reader:
            assert will_format.probe(reader) is True

        # Verify listing
        native_arc = garex.open_archive(arc_path, backend="native")
        assert native_arc.format == "ARC/Will"
        assert len(native_arc.entries()) == 2
        entry_names = {e.name.lower() for e in native_arc.entries()}
        assert entry_names == {"scene01.wsc", "bgm01.ogg"}

        # Extract and verify byte parity
        dest_dir = tmp_path / "out"
        native_arc.extract_all(dest_dir)
        assert (dest_dir / "scene01.wsc").read_bytes() == script_content
        assert (dest_dir / "bgm01.ogg").read_bytes() == audio_content

    def test_commercial_sincere_differential(self):
        """Test byte parity against commercial Will Co. Sincere archives if available."""
        sincere_dir = Path(r"D:\Visual Novel\Sincere")
        rio_arc = sincere_dir / "Rio.arc"
        se_arc = sincere_dir / "Se.arc"

        if not rio_arc.is_file():
            pytest.skip("Commercial Sincere assets not found on disk.")

        # Test Rio.arc (contains 269 .wsc scenario scripts)
        assert difftest_archive(rio_arc) is True

        # Test Se.arc (contains 222 .ogg sound effect audio files)
        if se_arc.is_file():
            assert difftest_archive(se_arc) is True
