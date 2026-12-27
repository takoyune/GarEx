"""Differential tests and verification for Native YU-RIS YPF format decoder and creator.

Verifies 100% byte and metadata parity between NativeBackend and BridgeBackend.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

import garex
from garex.backends.bridge import BridgeBackend
from garex.backends.native import NativeBackend
from garex.errors import CorruptArchiveError, UnsupportedFormatError
from tools.difftest import difftest_archive


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.mark.bridge
def test_native_ypf_read_parity_bridge_created(tmp_path: Path) -> None:
    """Verify NativeBackend parses and extracts Bridge-generated YPF archive with 100% byte parity."""
    src_dir = tmp_path / "ypf_src"
    src_dir.mkdir()

    # Create various sample files: text, binary, short, long
    (src_dir / "script.ybn").write_bytes(b"YSCR\x01\x00\x00\x00" + b"print('Hello Yuris!')" * 20)
    (src_dir / "notes.txt").write_text("YU-RIS native engine test", encoding="utf-8")
    (src_dir / "sound.wav").write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32)
    (src_dir / "subfolder").mkdir()
    (src_dir / "subfolder" / "data.bin").write_bytes(bytes(range(256)) * 4)

    archive_path = tmp_path / "bridge_generated.ypf"

    # 1. Create with bridge
    garex.create_archive(archive_path, src_dir, format="YPF", backend="bridge").close()

    # 2. Run differential test harness
    assert difftest_archive(archive_path, format_tag="YPF") is True

    # 3. Verify via public API with backend="native"
    with garex.open_archive(archive_path, backend="native") as arc:
        assert arc.format == "YPF"
        names = {e.name.replace("\\", "/") for e in arc.entries()}
        assert "script.ybn" in names
        assert "notes.txt" in names
        assert "sound.wav" in names
        assert "subfolder/data.bin" in names

        extract_dir = tmp_path / "native_extracted"
        arc.extract_all(extract_dir)

        assert (extract_dir / "script.ybn").read_bytes() == (src_dir / "script.ybn").read_bytes()
        assert (extract_dir / "notes.txt").read_text(encoding="utf-8") == "YU-RIS native engine test"
        assert (extract_dir / "sound.wav").read_bytes() == (src_dir / "sound.wav").read_bytes()
        assert (extract_dir / "subfolder" / "data.bin").read_bytes() == bytes(range(256)) * 4


@pytest.mark.bridge
def test_native_ypf_creation_bridge_verification(tmp_path: Path) -> None:
    """Verify Native-created YPF archive can be opened and extracted by GARbro Bridge."""
    src_dir = tmp_path / "native_src"
    src_dir.mkdir()

    f1 = src_dir / "main.ybn"
    f1.write_bytes(b"YSTB\x00\x00\x00\x00" + b"\x42" * 128)
    f2 = src_dir / "bg01.png"
    f2.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    f3 = src_dir / "readme.txt"
    f3.write_text("Created by GarEx Native YPF!\n", encoding="utf-8")

    out_ypf = tmp_path / "native_created.ypf"

    # Create using NativeBackend
    native = NativeBackend()
    native.create_archive(out_ypf, ["main.ybn", "bg01.png", "readme.txt"], base_dir=src_dir, format="YPF")

    # Verify with differential test
    assert difftest_archive(out_ypf, format_tag="YPF") is True

    # Open with BridgeBackend (GARbro oracle)
    bridge = BridgeBackend()
    b_info, b_entries = bridge.list_entries(out_ypf)
    assert b_info.format == "YPF"
    b_names = {e.name.replace("\\", "/") for e in b_entries}
    assert b_names == {"main.ybn", "bg01.png", "readme.txt"}

    # Extract via BridgeBackend and check SHA-256 byte parity
    bridge_dest = tmp_path / "bridge_extracted"
    bridge.extract(out_ypf, bridge_dest)

    assert (bridge_dest / "main.ybn").read_bytes() == f1.read_bytes()
    assert (bridge_dest / "bg01.png").read_bytes() == f2.read_bytes()
    assert (bridge_dest / "readme.txt").read_bytes() == f3.read_bytes()


def test_native_ypf_corrupt_signature(tmp_path: Path) -> None:
    """Verify Native backend rejects invalid or corrupted YPF signatures."""
    bad_file = tmp_path / "invalid.ypf"
    bad_file.write_bytes(b"NOT_YPF_SIGNATURE\x00\x00\x00\x00\x00\x00\x00\x00")

    native = NativeBackend()
    assert native.probe(bad_file) is None

    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(bad_file, backend="native")


def test_native_ypf_real_archive_parity() -> None:
    """Verify differential parity against real commercial YU-RIS archive if present on disk."""
    real_sample = Path(r"D:\Visual Novel\idk\pac\bgm.ypf")
    if not real_sample.is_file():
        pytest.skip("Real YU-RIS commercial archive not available on test machine")

    assert difftest_archive(real_sample, format_tag="YPF") is True

