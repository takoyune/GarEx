"""Differential tests and verification for Native AliceSoft AFA format decoder and creator.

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


def test_native_afa_real_archive_parity() -> None:
    """Verify differential parity against real commercial AliceSoft Rance01 archive."""
    real_sample = Path(r"D:\Visual Novel\AliceSoft\ランス01\Rance01CG.afa")
    if not real_sample.is_file():
        pytest.skip("Real AliceSoft Rance01CG.afa archive not available on test machine")

    assert difftest_archive(real_sample, format_tag="AFA") is True

    # Verify through public API
    with garex.open_archive(real_sample, backend="native") as arc:
        assert arc.format == "AFA"
        assert len(arc) == 1328
        first_entry = arc.entries()[0]
        assert first_entry.size == 606226


@pytest.mark.bridge
def test_native_afa_creation_and_bridge_verification(tmp_path: Path) -> None:
    """Verify Native-created AFA archive can be opened and extracted by GARbro Bridge."""
    src_dir = tmp_path / "afa_src"
    src_dir.mkdir()

    f1 = src_dir / "script.dcf"
    f1.write_bytes(b"ALICE_SCRIPT_DATA" * 50)
    f2 = src_dir / "cg01.qnt"
    f2.write_bytes(b"QNT_GRAPHIC_BINARY" * 80)
    f3 = src_dir / "readme.txt"
    f3.write_text("Created by GarEx Native AFA creator!\n", encoding="utf-8")

    out_afa = tmp_path / "native_created.afa"

    # Create using NativeBackend
    native = NativeBackend()
    native.create_archive(out_afa, ["script.dcf", "cg01.qnt", "readme.txt"], base_dir=src_dir, format="AFA")

    # Verify differential test
    assert difftest_archive(out_afa, format_tag="AFA") is True

    # Open with BridgeBackend (GARbro oracle)
    bridge = BridgeBackend()
    b_info, b_entries = bridge.list_entries(out_afa)
    assert b_info.format == "AFA"
    b_names = {e.name.replace("\\", "/") for e in b_entries}
    assert b_names == {"script.dcf", "cg01.qnt", "readme.txt"}

    # Extract via BridgeBackend and check SHA-256 byte parity
    bridge_dest = tmp_path / "bridge_extracted"
    bridge.extract(out_afa, bridge_dest)

    assert (bridge_dest / "script.dcf").read_bytes() == f1.read_bytes()
    assert (bridge_dest / "cg01.qnt").read_bytes() == f2.read_bytes()
    assert (bridge_dest / "readme.txt").read_bytes() == f3.read_bytes()


def test_native_afa_corrupt_signature(tmp_path: Path) -> None:
    """Verify Native backend rejects invalid or corrupted AFA signatures."""
    bad_file = tmp_path / "invalid.afa"
    bad_file.write_bytes(b"NOT_AFA_SIGNATURE\x00\x00\x00\x00\x00\x00\x00\x00")

    native = NativeBackend()
    assert native.probe(bad_file) is None

    with pytest.raises(UnsupportedFormatError):
        garex.open_archive(bad_file, backend="native")

