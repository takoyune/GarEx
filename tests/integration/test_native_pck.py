"""Differential tests and verification for Native CIRCUS PCK format decoder and creator.

Verifies 100% byte and metadata parity between NativeBackend and BridgeBackend.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

import garex
from garex.backends.bridge import BridgeBackend
from garex.backends.native import NativeBackend
from garex.errors import UnsupportedFormatError
from tools.difftest import difftest_archive


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_native_pck_real_archive_parity_title() -> None:
    """Verify differential parity against real commercial Circus TITLE_SD_1.PCK."""
    real_sample = Path(r"D:\Visual Novel\CIRCUS\EF\AdvData\GRP\TITLE_SD_1.PCK")
    if not real_sample.is_file():
        pytest.skip("Real Circus TITLE_SD_1.PCK archive not available on test machine")

    assert difftest_archive(real_sample, format_tag="PCK/CIRCUS") is True

    # Verify through public API
    with garex.open_archive(real_sample, backend="native") as arc:
        assert arc.format == "PCK/CIRCUS"
        assert len(arc) == 19
        first_entry = arc.entries()[0]
        assert first_entry.size == 245287


def test_native_pck_real_archive_parity_battle() -> None:
    """Verify differential parity against real commercial Circus eff_atk01.PCK."""
    real_sample = Path(r"D:\Visual Novel\CIRCUS\EF\AdvData\GRP\battle\eff_atk01.PCK")
    if not real_sample.is_file():
        pytest.skip("Real Circus eff_atk01.PCK archive not available on test machine")

    assert difftest_archive(real_sample, format_tag="PCK/CIRCUS") is True


@pytest.mark.bridge
def test_native_pck_creation_bridge_verification(tmp_path: Path) -> None:
    """Verify Native-created Circus PCK archive can be opened and extracted by GARbro Bridge."""
    src_dir = tmp_path / "pck_src"
    src_dir.mkdir()

    f1 = src_dir / "001.crx"
    f1.write_bytes(b"CRX_SAMPLE_IMAGE_1" * 30)
    f2 = src_dir / "002.crx"
    f2.write_bytes(b"CRX_SAMPLE_IMAGE_2" * 45)
    f3 = src_dir / "script.txt"
    f3.write_text("Circus Da Capo dialogue text\n", encoding="utf-8")

    out_pck = tmp_path / "native_created.pck"

    # Create using NativeBackend
    native = NativeBackend()
    native.create_archive(out_pck, ["001.crx", "002.crx", "script.txt"], base_dir=src_dir, format="PCK/CIRCUS")

    # Verify with differential test
    assert difftest_archive(out_pck, format_tag="PCK/CIRCUS") is True

    # Open with BridgeBackend (GARbro oracle)
    bridge = BridgeBackend()
    b_info, b_entries = bridge.list_entries(out_pck)
    assert b_info.format == "PCK/CIRCUS"
    b_names = {e.name.replace("\\", "/") for e in b_entries}
    assert b_names == {"001.crx", "002.crx", "script.txt"}

    # Extract via BridgeBackend and check SHA-256 byte parity
    bridge_dest = tmp_path / "bridge_extracted"
    bridge.extract(out_pck, bridge_dest)

    assert (bridge_dest / "001.crx").read_bytes() == f1.read_bytes()
    assert (bridge_dest / "002.crx").read_bytes() == f2.read_bytes()
    assert (bridge_dest / "script.txt").read_bytes() == f3.read_bytes()


def test_native_pck_corrupt_signature(tmp_path: Path) -> None:
    """Verify Native backend rejects invalid or corrupted PCK archives."""
    bad_file = tmp_path / "invalid.pck"
    bad_file.write_bytes(b"\x00\x00\x00\x00" * 8)

    native = NativeBackend()
    assert native.probe(bad_file) is None

    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(bad_file, backend="native")

