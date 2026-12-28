"""Integration tests for pure-Python CatSystem2 HG3 archive port.

Verifies:
1. Invalid signature rejection (probe and list_entries).
2. Corrupt bounds rejection (truncated file, invalid section_size, out-of-bounds stdinfo_size, no entries, bad entry bounds).
3. Valid single- and multi-image HG3 container parsing and extraction (including zero section_size and non-img skip).
4. Guarded differential parity check against GARbro Bridge.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.catsystem_hg3 import Hg3Format
from garex.errors import CorruptArchiveError
from garex.models import Entry


def _make_hg3_section(
    payload_after_stdinfo: bytes = b"img0000\x00" + b"\x11" * 32,
    stdinfo_size: int = 0x30,
    *,
    tag: bytes = b"stdinfo\x00",
    use_zero_size: bool = False,
) -> tuple[bytes, bytes]:
    """Build a synthetic HG3 section and return (full_section, expected_entry_bytes)."""
    stdinfo_body = bytearray(stdinfo_size)
    stdinfo_body[: len(tag)] = tag
    if len(stdinfo_body) >= 0x0C:
        struct.pack_into("<I", stdinfo_body, 0x08, stdinfo_size)
    entry_bytes = bytes(stdinfo_body) + payload_after_stdinfo
    declared_size = 0 if use_zero_size else len(entry_bytes) + 8
    prefix = struct.pack("<II", declared_size, 0)
    return prefix + entry_bytes, entry_bytes


def _build_hg3(sections: list[bytes]) -> bytes:
    """Wrap HG3 sections with the 12-byte HG-3 header."""
    header = b"HG-3" + struct.pack("<II", 0x0C, 0x0300)
    return header + b"".join(sections)


def test_hg3_invalid_signature(tmp_path: Path) -> None:
    """Reject files with invalid signature in both probe and list_entries."""
    bad_path = tmp_path / "bad.hg3"
    bad_data = b"NOPE" + b"\x00" * 64
    bad_path.write_bytes(bad_data)

    fmt = Hg3Format()
    assert fmt.can_write is False
    assert fmt.aliases == ()

    reader = BinaryReader(bad_data, name="bad.hg3")
    assert fmt.probe(reader) is False
    with pytest.raises(CorruptArchiveError, match="signature"):
        fmt.list_entries(reader, bad_path)


def test_hg3_corrupt_bounds(tmp_path: Path) -> None:
    """Reject truncated headers, invalid section sizes, out-of-bounds stdinfo, and empty dirs."""
    fmt = Hg3Format()

    # Too short
    short_data = b"HG-3\x0c\x00\x00\x00\x00\x00\x00\x00"
    short_reader = BinaryReader(short_data, name="short.hg3")
    assert fmt.probe(short_reader) is False
    with pytest.raises(CorruptArchiveError):
        fmt.list_entries(short_reader, tmp_path / "short.hg3")

    # section_size < 8 (nonzero)
    bad_sec_size = b"HG-3" + struct.pack("<II", 0x0C, 0) + struct.pack("<II", 4, 0) + b"stdinfo\x00" + b"\x00" * 32
    with pytest.raises(CorruptArchiveError, match="section size"):
        fmt.list_entries(BinaryReader(bad_sec_size, name="s.hg3"), tmp_path / "s.hg3")

    # section_size extends past EOF
    sec, _ = _make_hg3_section()
    truncated = _build_hg3([sec])[:-4]
    with pytest.raises(CorruptArchiveError, match="exceeds file length"):
        fmt.list_entries(BinaryReader(truncated, name="t.hg3"), tmp_path / "t.hg3")

    # stdinfo_size extends past section end
    bad_stdinfo_body = b"stdinfo\x00" + struct.pack("<I", 0x9999) + b"\x00" * 20
    bad_stdinfo_sec = struct.pack("<II", len(bad_stdinfo_body) + 8, 0) + bad_stdinfo_body
    with pytest.raises(CorruptArchiveError, match="stdinfo_size"):
        fmt.list_entries(BinaryReader(_build_hg3([bad_stdinfo_sec]), name="u.hg3"), tmp_path / "u.hg3")

    # Valid section but no "img" marker -> zero entries -> CorruptArchiveError
    non_img_sec, _ = _make_hg3_section(payload_after_stdinfo=b"meta\x00\x00\x00\x00" + b"\x22" * 16)
    with pytest.raises(CorruptArchiveError, match="No valid HG3 image entries"):
        fmt.list_entries(BinaryReader(_build_hg3([non_img_sec]), name="n.hg3"), tmp_path / "n.hg3")

    # read_entry with out-of-bounds offset/size
    valid_sec, _ = _make_hg3_section()
    valid_reader = BinaryReader(_build_hg3([valid_sec]), name="v.hg3")
    with pytest.raises(CorruptArchiveError, match="extends past EOF"):
        fmt.read_entry(valid_reader, Entry(name="v#0000", size=9999, offset=0x14, type="image"))
    with pytest.raises(CorruptArchiveError, match="negative"):
        fmt.read_entry(valid_reader, Entry(name="v#0000", size=10, offset=-1, type="image"))


def test_hg3_multi_image_extract_and_skip(tmp_path: Path) -> None:
    """Parse multi-image HG3 container, skip non-img section, handle trailing zero section_size."""
    sec0, exp0 = _make_hg3_section(payload_after_stdinfo=b"img0000\x00" + b"\xAA" * 24)
    sec1, _ = _make_hg3_section(payload_after_stdinfo=b"skip\x00\x00\x00\x00" + b"\xBB" * 16)
    sec2, exp2 = _make_hg3_section(
        payload_after_stdinfo=b"img_jpg\x00" + b"\xCC" * 40,
        use_zero_size=True,
    )

    arc_path = tmp_path / "sprite.hg3"
    arc_path.write_bytes(_build_hg3([sec0, sec1, sec2]))

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "HG3"
        entries = arc.entries()
        assert len(entries) == 2

        assert entries[0].name == "sprite#0000"
        assert entries[0].type == "image"
        assert entries[0].offset == 0x0C + 8
        assert entries[0].size == len(exp0)

        assert entries[1].name == "sprite#0002"
        assert entries[1].type == "image"
        assert entries[1].size == len(exp2)

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)
        assert (out_dir / "sprite#0000").read_bytes() == exp0
        assert (out_dir / "sprite#0002").read_bytes() == exp2


@pytest.mark.bridge
def test_hg3_bridge_parity(tmp_path: Path) -> None:
    """Verify differential parity with GARbro Bridge when available."""
    difftest_mod = pytest.importorskip("tools.difftest")
    sec0, _ = _make_hg3_section(payload_after_stdinfo=b"img0000\x00" + b"\xAA" * 24)
    sec1, _ = _make_hg3_section(payload_after_stdinfo=b"img0000\x00" + b"\xBB" * 32, use_zero_size=True)
    arc_path = tmp_path / "parity.hg3"
    arc_path.write_bytes(_build_hg3([sec0, sec1]))

    assert difftest_mod.difftest_archive(arc_path, format_tag="HG3") is True
