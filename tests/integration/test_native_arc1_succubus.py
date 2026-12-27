"""Integration and unit tests for pure-Python Succubus ARC/ARC1 (.arc) decoder & creator."""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.arc1_succubus import SuccubusArc1Format
from garex.errors import CorruptArchiveError
from garex.models import Entry


@pytest.fixture
def arc1_format() -> SuccubusArc1Format:
    return SuccubusArc1Format()


def _build_arc1(
    entries: list[tuple[bytes, bytes]],
    *,
    index_offset: int | None = None,
    reserved: int = 0,
    count_override: int | None = None,
) -> bytes:
    """Helper to build a synthetic Succubus ARC1 archive buffer."""
    count = len(entries)
    if index_offset is None:
        index_offset = 0x10

    header_size = 0x10
    data_start = max(header_size, index_offset + count * 0x18)

    # Pad between header and index_offset if index_offset > 0x10
    buf = bytearray()
    header_count = count if count_override is None else count_override
    buf.extend(struct.pack("<4siII", b"ARC1", header_count, index_offset, reserved))
    if index_offset > len(buf):
        buf.extend(b"\x00" * (index_offset - len(buf)))

    # Write index records and collect payloads
    payloads = bytearray()
    curr_offset = data_start
    for raw_name, data in entries:
        padded_name = raw_name.ljust(0x10, b"\x00")[:0x10]
        buf.extend(padded_name)
        buf.extend(struct.pack("<II", len(data), curr_offset))
        payloads.extend(data)
        curr_offset += len(data)

    if len(buf) < data_start:
        buf.extend(b"\x00" * (data_start - len(buf)))
    buf.extend(payloads)
    return bytes(buf)


class TestNativeSuccubusArc1:
    """Test suite for Succubus ARC/ARC1 native format."""

    def test_registration_and_aliases(self):
        fmt_primary = get_native_format("ARC/ARC1")
        fmt_alias = get_native_format("SUCCUBUS/ARC1")
        assert fmt_primary is not None
        assert fmt_primary is fmt_alias
        assert fmt_primary.can_write is True
        assert "arc" in fmt_primary.extensions
        assert "SUCCUBUS/ARC1" in fmt_primary.aliases

    def test_probe_valid_and_invalid(self, arc1_format: SuccubusArc1Format):
        valid = _build_arc1([(b"test.txt", b"hello")])
        with BinaryReader(valid, name="valid.arc") as reader:
            assert arc1_format.probe(reader) is True

        # Empty / too short
        with BinaryReader(b"ARC1\x01\x00\x00\x00", name="short.arc") as reader:
            assert arc1_format.probe(reader) is False

        # Wrong magic
        with BinaryReader(b"ARC2" + valid[4:], name="badmagic.arc") as reader:
            assert arc1_format.probe(reader) is False

        # Zero count
        zero_count = struct.pack("<4siII", b"ARC1", 0, 0x10, 0)
        with BinaryReader(zero_count, name="zero.arc") as reader:
            assert arc1_format.probe(reader) is False

        # Negative count
        neg_count = struct.pack("<4siII", b"ARC1", -5, 0x10, 0)
        with BinaryReader(neg_count, name="neg.arc") as reader:
            assert arc1_format.probe(reader) is False

        # Huge insane count
        huge_count = struct.pack("<4siII", b"ARC1", 0x50000, 0x10, 0)
        with BinaryReader(huge_count, name="huge.arc") as reader:
            assert arc1_format.probe(reader) is False

        # index_offset < 0x10
        bad_idx = struct.pack("<4siII", b"ARC1", 1, 0x08, 0) + b"\x00" * 0x20
        with BinaryReader(bad_idx, name="badidx.arc") as reader:
            assert arc1_format.probe(reader) is False

        # Truncated index table
        trunc_idx = struct.pack("<4siII", b"ARC1", 2, 0x10, 0) + b"\x00" * 0x18
        with BinaryReader(trunc_idx, name="truncidx.arc") as reader:
            assert arc1_format.probe(reader) is False

        # First entry out of bounds
        oob_entry = struct.pack("<4siII", b"ARC1", 1, 0x10, 0) + b"a.bin".ljust(0x10, b"\x00") + struct.pack("<II", 500, 0x28)
        with BinaryReader(oob_entry, name="oob.arc") as reader:
            assert arc1_format.probe(reader) is False

    def test_list_entries_corrupt_raises(self, arc1_format: SuccubusArc1Format):
        # Truncated header
        with BinaryReader(b"ARC1\x01\x00", name="short.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                arc1_format.list_entries(reader, Path("short.arc"))

        # Wrong magic
        with BinaryReader(b"NOPE" + b"\x00" * 40, name="bad.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                arc1_format.list_entries(reader, Path("bad.arc"))

        # Insane count
        bad_count = struct.pack("<4siII", b"ARC1", 0, 0x10, 0)
        with BinaryReader(bad_count, name="zero.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                arc1_format.list_entries(reader, Path("zero.arc"))

        # index_offset < 0x10
        bad_idx = struct.pack("<4siII", b"ARC1", 1, 0x0C, 0) + b"\x00" * 40
        with BinaryReader(bad_idx, name="badidx.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                arc1_format.list_entries(reader, Path("badidx.arc"))

        # Second entry exceeds archive size
        buf = bytearray(struct.pack("<4siII", b"ARC1", 2, 0x10, 0))
        buf.extend(b"ok.txt".ljust(0x10, b"\x00") + struct.pack("<II", 4, 0x40))
        buf.extend(b"bad.txt".ljust(0x10, b"\x00") + struct.pack("<II", 100, 0x44))
        buf.extend(b"1234")
        with BinaryReader(bytes(buf), name="oob2.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                arc1_format.list_entries(reader, Path("oob2.arc"))

    def test_read_entry_bounds_checks(self, arc1_format: SuccubusArc1Format):
        data = _build_arc1([(b"a.bin", b"abcdef")])
        with BinaryReader(data, name="a.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                arc1_format.read_entry(reader, Entry(name="bad", size=10, offset=len(data) - 2))
            with pytest.raises(CorruptArchiveError):
                arc1_format.read_entry(reader, Entry(name="neg", size=-1, offset=0))
            with pytest.raises(CorruptArchiveError):
                arc1_format.read_entry(reader, Entry(name="negoff", size=1, offset=-1))

    def test_voice_archive_type_hint_and_custom_index_offset(self, arc1_format: SuccubusArc1Format):
        # Entries with no known extension inside voice.arc should be typed as "audio"
        data = _build_arc1([(b"v001", b"RIFFDATA"), (b"bg.png", b"\x89PNG")], index_offset=0x20)
        with BinaryReader(data, name="voice.arc") as reader:
            assert arc1_format.probe(reader) is True
            info, entries = arc1_format.list_entries(reader, Path("voice.arc"))
            assert info.format == "ARC/ARC1"
            assert info.count == 2
            by_name = {e.name: e for e in entries}
            assert by_name["v001"].type == "audio"
            assert by_name["bg.png"].type == "image"
            assert arc1_format.read_entry(reader, by_name["v001"]) == b"RIFFDATA"

    def test_create_rejects_empty_and_overlong_name(self, tmp_path: Path, arc1_format: SuccubusArc1Format):
        out = io.BytesIO()
        with pytest.raises(ValueError):
            arc1_format.create(out, [], base_dir=tmp_path)

        long_name = "a" * 17 + ".txt"
        (tmp_path / long_name).write_bytes(b"data")
        with pytest.raises(ValueError):
            arc1_format.create(io.BytesIO(), [long_name], base_dir=tmp_path)

    def test_create_and_read_roundtrip(self, tmp_path: Path, arc1_format: SuccubusArc1Format):
        """Test creating an ARC/ARC1 archive via garex API and extracting all entries."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        files = {
            "script.txt": b"Succubus script data: \x93\xfa\x96\x7b\x8c\xea",
            "voice01.wav": b"RIFF" + bytes(range(64)),
            "empty.bin": b"",
            "cg01.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
        }
        for name, content in files.items():
            (src_dir / name).write_bytes(content)

        arc_path = tmp_path / "data.arc"
        garex.create_archive(
            arc_path,
            list(files.keys()),
            base_dir=src_dir,
            format="ARC/ARC1",
            backend="native",
        )
        assert arc_path.is_file()

        with BinaryReader.open_file(arc_path) as reader:
            assert arc1_format.probe(reader) is True

        native_arc = garex.open_archive(arc_path, backend="native")
        assert native_arc.format == "ARC/ARC1"
        entries = native_arc.entries()
        assert len(entries) == len(files)
        assert {e.name for e in entries} == set(files.keys())

        dest_dir = tmp_path / "out"
        native_arc.extract_all(dest_dir)
        for name, expected in files.items():
            assert (dest_dir / name).read_bytes() == expected

    @pytest.mark.bridge
    def test_bridge_parity_roundtrip(self, tmp_path: Path):
        """Verify byte-for-byte parity between native and GARbro bridge when available."""
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge assemblies not available.")

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "hello.txt").write_bytes(b"Hello from Succubus ARC1!")
        (src_dir / "tone.wav").write_bytes(b"RIFF" + b"\x01\x02\x03\x04" * 8)

        arc_path = tmp_path / "parity.arc"
        garex.create_archive(
            arc_path,
            ["hello.txt", "tone.wav"],
            base_dir=src_dir,
            format="ARC/ARC1",
            backend="native",
        )

        bridge_arc = garex.open_archive(arc_path, backend="bridge")
        assert bridge_arc.format == "ARC/ARC1"
        b_dest = tmp_path / "bridge_out"
        bridge_arc.extract_all(b_dest)
        assert (b_dest / "hello.txt").read_bytes() == (src_dir / "hello.txt").read_bytes()
        assert (b_dest / "tone.wav").read_bytes() == (src_dir / "tone.wav").read_bytes()
