"""Integration and differential tests for pure-Python KiriKiri XP3 port.

Verifies:
1. Native XP3 creation and extraction roundtrip.
2. Cross-backend compatibility: Native creates XP3 -> Bridge reads and extracts with 100% byte parity.
3. Cross-backend compatibility: Bridge creates XP3 -> Native reads and extracts with 100% byte parity.
4. Metadata parity (entry names, sizes).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

import garex
from tools.difftest import difftest_archive


@pytest.fixture
def xp3_test_src(tmp_path: Path) -> Path:
    """Synthetic directory structure for XP3 tests."""
    src_dir = tmp_path / "xp3_src"
    src_dir.mkdir()

    (src_dir / "scenario").mkdir()
    (src_dir / "scenario" / "first.tjs").write_bytes(b"function test() { return 42; }\r\n" * 20)

    (src_dir / "bg").mkdir()
    (src_dir / "bg" / "title.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 200 + b"IEND\xaeB`\x82")

    (src_dir / "audio").mkdir()
    (src_dir / "audio" / "se01.wav").write_bytes(b"RIFF" + b"\x00" * 150 + b"WAVEfmt ")

    (src_dir / "readme.txt").write_text("KiriKiri XP3 native port test with Unicode: 桜, 日本語", encoding="utf-8")
    return src_dir


def test_native_xp3_roundtrip(tmp_path: Path, xp3_test_src: Path) -> None:
    """Test pure native XP3 creation and native extraction."""
    arc_path = tmp_path / "test_native.xp3"

    garex.create_archive(arc_path, xp3_test_src, format="XP3", backend="native").close()
    assert arc_path.is_file()

    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "XP3"
        entries = arc.entries()
        assert len(entries) == 4

        extract_dir = tmp_path / "native_extracted"
        arc.extract_all(extract_dir)

        assert (extract_dir / "scenario" / "first.tjs").read_bytes() == (xp3_test_src / "scenario" / "first.tjs").read_bytes()
        assert (extract_dir / "bg" / "title.png").read_bytes() == (xp3_test_src / "bg" / "title.png").read_bytes()
        assert (extract_dir / "audio" / "se01.wav").read_bytes() == (xp3_test_src / "audio" / "se01.wav").read_bytes()
        assert (extract_dir / "readme.txt").read_text(encoding="utf-8") == (xp3_test_src / "readme.txt").read_text(encoding="utf-8")


@pytest.mark.bridge
def test_native_xp3_bridge_verification(tmp_path: Path, xp3_test_src: Path) -> None:
    """Test that GARbro Bridge opens and extracts native-created XP3 with 100% parity."""
    arc_path = tmp_path / "test_for_bridge.xp3"

    garex.create_archive(arc_path, xp3_test_src, format="XP3", backend="native").close()

    # Differential test suite verification (GARbro Bridge vs Native)
    assert difftest_archive(arc_path, format_tag="XP3") is True

    # Open directly via bridge
    with garex.open_archive(arc_path, backend="bridge") as arc:
        assert arc.format == "XP3"
        ext_dir = tmp_path / "bridge_extracted"
        arc.extract_all(ext_dir)

        assert (ext_dir / "scenario" / "first.tjs").read_bytes() == (xp3_test_src / "scenario" / "first.tjs").read_bytes()
        assert (ext_dir / "readme.txt").read_text(encoding="utf-8") == (xp3_test_src / "readme.txt").read_text(encoding="utf-8")


@pytest.mark.bridge
def test_bridge_created_xp3_native_verification(tmp_path: Path, xp3_test_src: Path) -> None:
    """Test that Native opens and extracts bridge-created XP3 with 100% parity."""
    arc_path = tmp_path / "test_from_bridge.xp3"

    garex.create_archive(arc_path, xp3_test_src, format="XP3", backend="bridge").close()

    # Differential test suite
    assert difftest_archive(arc_path, format_tag="XP3") is True

    # Open directly via native
    with garex.open_archive(arc_path, backend="native") as arc:
        assert arc.format == "XP3"
        ext_dir = tmp_path / "native_from_bridge"
        arc.extract_all(ext_dir)

        assert (ext_dir / "scenario" / "first.tjs").read_bytes() == (xp3_test_src / "scenario" / "first.tjs").read_bytes()
        assert (ext_dir / "readme.txt").read_text(encoding="utf-8") == (xp3_test_src / "readme.txt").read_text(encoding="utf-8")


def test_xp3_unicode_filenames_empty_and_raw_segment(tmp_path: Path) -> None:
    """Verify non-ASCII filenames, 0-byte files, and incompressible raw segments."""
    src_dir = tmp_path / "xp3_edge"
    (src_dir / "シナリオ").mkdir(parents=True)
    unicode_file = src_dir / "シナリオ" / "日本語テスト_桜.ks"
    unicode_file.write_text("こんにちは、世界！\n", encoding="utf-8")

    empty_file = src_dir / "empty.txt"
    empty_file.write_bytes(b"")

    # Deterministic incompressible pseudo-random bytes (forces raw segment)
    import random
    rng = random.Random(42)
    raw_bytes = bytes(rng.getrandbits(8) for _ in range(512))
    raw_file = src_dir / "random.bin"
    raw_file.write_bytes(raw_bytes)

    arc_path = tmp_path / "edge.xp3"
    garex.create_archive(arc_path, src_dir, format="XP3", backend="native").close()

    with garex.open_archive(arc_path, backend="native") as arc:
        entries = {e.name: e for e in arc.entries()}
        assert len(entries) == 3
        assert "シナリオ/日本語テスト_桜.ks" in entries
        assert entries["empty.txt"].size == 0
        assert entries["random.bin"].packed_size is None  # stored raw

        out_dir = tmp_path / "edge_out"
        arc.extract_all(out_dir)
        assert hashlib.sha256((out_dir / "シナリオ" / "日本語テスト_桜.ks").read_bytes()).hexdigest() == hashlib.sha256(unicode_file.read_bytes()).hexdigest()
        assert (out_dir / "empty.txt").read_bytes() == b""
        assert hashlib.sha256((out_dir / "random.bin").read_bytes()).hexdigest() == hashlib.sha256(raw_bytes).hexdigest()


def test_xp3_adler32_tamper_detected(tmp_path: Path) -> None:
    """Tampering an uncompressed XP3 segment must raise CorruptArchiveError."""
    import random
    src_dir = tmp_path / "xp3_tamper"
    src_dir.mkdir()
    rng = random.Random(7)
    data = bytes(rng.getrandbits(8) for _ in range(128))
    (src_dir / "payload.bin").write_bytes(data)

    arc_path = tmp_path / "tamper.xp3"
    garex.create_archive(arc_path, src_dir, format="XP3", backend="native").close()

    # Flip one byte inside the raw payload region (immediately after 19-byte header)
    buf = bytearray(arc_path.read_bytes())
    buf[25] ^= 0xFF
    arc_path.write_bytes(bytes(buf))

    with garex.open_archive(arc_path, backend="native") as arc:
        with pytest.raises(garex.CorruptArchiveError, match="Adler-32 mismatch"):
            arc.read("payload.bin")


def test_xp3_path_traversal_blocked(tmp_path: Path) -> None:
    """XP3 entry containing '../' must be blocked by extract_all."""
    import struct
    import zlib
    from garex.backends.native.formats.xp3 import XP3_MAGIC, _build_file_chunk

    payload = b"evil"
    offset = len(XP3_MAGIC) + 8
    raw_index = _build_file_chunk("../escape.txt", offset, len(payload), len(payload), False, zlib.adler32(payload) & 0xFFFFFFFF)
    comp_index = zlib.compress(raw_index)
    idx_offset = offset + len(payload)
    arc_bytes = XP3_MAGIC + struct.pack("<q", idx_offset) + payload + b"\x01" + struct.pack("<qq", len(comp_index), len(raw_index)) + comp_index

    arc_path = tmp_path / "traversal.xp3"
    arc_path.write_bytes(arc_bytes)

    out_dir = tmp_path / "safe_out"
    out_dir.mkdir()
    with garex.open_archive(arc_path, backend="native") as arc:
        with pytest.raises(garex.UnsafePathError):
            arc.extract_all(out_dir)
    assert not (tmp_path / "escape.txt").exists()


def test_xp3_corrupt_variants_raise(tmp_path: Path) -> None:
    """Bad magic, truncated header, OOB index offset, and corrupt index raise CorruptArchiveError."""
    import struct
    from garex.backends.native.formats.xp3 import XP3_MAGIC
    from garex.backends.native.binary import BinaryReader
    from garex.backends.native.formats.xp3 import Xp3Format

    fmt = Xp3Format()

    cases = {
        "bad_magic.xp3": b"NOTXP3\x00" + b"\x00" * 32,
        "truncated.xp3": XP3_MAGIC[:8],
        "oob_index.xp3": XP3_MAGIC + struct.pack("<q", 999999),
        "bad_zlib.xp3": XP3_MAGIC + struct.pack("<q", 19) + b"\x01" + struct.pack("<qq", 10, 100) + b"not_zlib!!",
    }
    for name, content in cases.items():
        p = tmp_path / name
        p.write_bytes(content)
        with BinaryReader.open_file(p) as reader:
            with pytest.raises(garex.CorruptArchiveError):
                fmt.list_entries(reader, p)
