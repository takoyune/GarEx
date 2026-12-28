"""Integration and unit tests for pure-Python Tanaka Tatsuhiro ARC0/WILL (.arc) codec."""

from __future__ import annotations

import hashlib
import io
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.tanaka_arc0 import TanakaArc0Format
from garex.errors import CorruptArchiveError
from garex.models import Entry


@pytest.fixture
def arc0_format() -> TanakaArc0Format:
    return TanakaArc0Format()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _build_arc0(
    entries: list[tuple[bytes, bytes]],
    *,
    magic: bytes = b"ARC0",
    total_size_override: int | None = None,
    count_override: int | None = None,
    entry_reserved: int = 0,
    header_reserved: int = 0,
) -> bytes:
    """Build a synthetic ARC0/WILL archive buffer."""
    count = len(entries)
    index_offset = 0x10
    data_start = index_offset + count * 0x20

    payloads = bytearray()
    index = bytearray()
    curr_offset = data_start
    for raw_name, data in entries:
        padded_name = raw_name.ljust(0x14, b"\x00")[:0x14]
        index.extend(struct.pack("<III", curr_offset, len(data), entry_reserved))
        index.extend(padded_name)
        payloads.extend(data)
        curr_offset += len(data)

    total_size = curr_offset if total_size_override is None else total_size_override
    header_count = count if count_override is None else count_override
    header = struct.pack("<4sIiI", magic, total_size, header_count, header_reserved)
    return header + bytes(index) + bytes(payloads)


class TestNativeTanakaArc0:
    """Test suite for Tanaka Tatsuhiro ARC0/WILL native format."""

    def test_registration_and_metadata(self):
        fmt = get_native_format("ARC0/WILL")
        assert fmt is not None
        assert fmt.tag == "ARC0/WILL"
        assert fmt.aliases == ()
        assert fmt.can_write is True
        assert "arc" in fmt.extensions

    @pytest.mark.parametrize("magic", [b"ARC0", b"TFA0"])
    def test_valid_signatures_probe_and_list(self, arc0_format: TanakaArc0Format, magic: bytes):
        data = _build_arc0([(b"script.txt", b"hello world"), (b"bgm.ogg", b"OggS\x00\x02")], magic=magic)
        with BinaryReader(data, name="sample.arc") as reader:
            assert arc0_format.probe(reader) is True
            info, entries = arc0_format.list_entries(reader, Path("sample.arc"))
            assert info.format == "ARC0/WILL"
            assert info.count == 2
            assert info.backend == "native"
            assert entries[0].name == "script.txt"
            assert entries[0].type == "script"
            assert entries[1].name == "bgm.ogg"
            assert entries[1].type == "audio"
            assert arc0_format.read_entry(reader, entries[0]) == b"hello world"
            assert arc0_format.read_entry(reader, entries[1]) == b"OggS\x00\x02"

    def test_invalid_signatures_rejected(self, arc0_format: TanakaArc0Format):
        valid = _build_arc0([(b"a.bin", b"1234")])
        bad_magic = b"ARC1" + valid[4:]
        with BinaryReader(bad_magic, name="badmagic.arc") as reader:
            assert arc0_format.probe(reader) is False
            with pytest.raises(CorruptArchiveError):
                arc0_format.list_entries(reader, Path("badmagic.arc"))

        with BinaryReader(b"ARC0\x10\x00", name="short.arc") as reader:
            assert arc0_format.probe(reader) is False
            with pytest.raises(CorruptArchiveError):
                arc0_format.list_entries(reader, Path("short.arc"))

    def test_corrupt_bounds_rejected(self, arc0_format: TanakaArc0Format):
        # total_size mismatch
        bad_total = _build_arc0([(b"a.bin", b"1234")], total_size_override=999)
        with BinaryReader(bad_total, name="badtotal.arc") as reader:
            assert arc0_format.probe(reader) is False
            with pytest.raises(CorruptArchiveError):
                arc0_format.list_entries(reader, Path("badtotal.arc"))

        # zero / negative / insane count
        for bad_count in (0, -1, 0x50000):
            buf = struct.pack("<4sIiI", b"ARC0", 0x10, bad_count, 0)
            with BinaryReader(buf, name="badcount.arc") as reader:
                assert arc0_format.probe(reader) is False
                with pytest.raises(CorruptArchiveError):
                    arc0_format.list_entries(reader, Path("badcount.arc"))

        # truncated index table
        trunc_idx = struct.pack("<4sIiI", b"ARC0", 0x10 + 0x20, 2, 0) + b"\x00" * 0x20
        with BinaryReader(trunc_idx, name="truncidx.arc") as reader:
            assert arc0_format.probe(reader) is False
            with pytest.raises(CorruptArchiveError):
                arc0_format.list_entries(reader, Path("truncidx.arc"))

        # first entry placement out of bounds
        total = 0x10 + 0x20 + 4
        oob1 = (
            struct.pack("<4sIiI", b"ARC0", total, 1, 0)
            + struct.pack("<III", 0x30, 100, 0)
            + b"oob.bin".ljust(0x14, b"\x00")
            + b"1234"
        )
        with BinaryReader(oob1, name="oob1.arc") as reader:
            assert arc0_format.probe(reader) is False
            with pytest.raises(CorruptArchiveError):
                arc0_format.list_entries(reader, Path("oob1.arc"))

        # second entry placement out of bounds
        total2 = 0x10 + 0x40 + 4
        oob2 = (
            struct.pack("<4sIiI", b"ARC0", total2, 2, 0)
            + struct.pack("<III", 0x50, 4, 0)
            + b"ok.bin".ljust(0x14, b"\x00")
            + struct.pack("<III", 0x54, 10, 0)
            + b"bad.bin".ljust(0x14, b"\x00")
            + b"1234"
        )
        with BinaryReader(oob2, name="oob2.arc") as reader:
            assert arc0_format.probe(reader) is False
            with pytest.raises(CorruptArchiveError):
                arc0_format.list_entries(reader, Path("oob2.arc"))

    def test_read_entry_bounds_checks(self, arc0_format: TanakaArc0Format):
        data = _build_arc0([(b"a.bin", b"abcdef")])
        with BinaryReader(data, name="a.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                arc0_format.read_entry(reader, Entry(name="oob", size=10, offset=len(data) - 2))
            with pytest.raises(CorruptArchiveError):
                arc0_format.read_entry(reader, Entry(name="negsize", size=-1, offset=0))
            with pytest.raises(CorruptArchiveError):
                arc0_format.read_entry(reader, Entry(name="negoff", size=1, offset=-1))

    def test_create_validation(self, tmp_path: Path, arc0_format: TanakaArc0Format):
        with pytest.raises(ValueError):
            arc0_format.create(io.BytesIO(), [], base_dir=tmp_path)

        long_name = "a" * 17 + ".txt"
        (tmp_path / long_name).write_bytes(b"data")
        with pytest.raises(ValueError):
            arc0_format.create(io.BytesIO(), [long_name], base_dir=tmp_path)

    def test_create_and_read_roundtrip_sha256(self, tmp_path: Path, arc0_format: TanakaArc0Format):
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        files = {
            "hello.txt": b"Tanaka ARC0/WILL payload data!",
            "empty.bin": b"",
            "cg01.png": b"\x89PNG\r\n\x1a\n" + bytes(range(64)),
            "ボイス.wav": b"RIFF" + b"\x11\x22\x33\x44" * 8,
        }
        for name, content in files.items():
            (src_dir / name).write_bytes(content)

        arc_path = tmp_path / "data.arc"
        garex.create_archive(
            arc_path,
            list(files.keys()),
            base_dir=src_dir,
            format="ARC0/WILL",
            backend="native",
        )
        assert arc_path.is_file()

        with BinaryReader.open_file(arc_path) as reader:
            assert arc0_format.probe(reader) is True

        native_arc = garex.open_archive(arc_path, backend="native")
        assert native_arc.format == "ARC0/WILL"
        entries = native_arc.entries()
        assert len(entries) == len(files)
        assert {e.name for e in entries} == set(files.keys())

        dest_dir = tmp_path / "out"
        native_arc.extract_all(dest_dir)
        for name, expected in files.items():
            extracted = (dest_dir / name).read_bytes()
            assert _sha256(extracted) == _sha256(expected)

    @pytest.mark.bridge
    def test_bridge_parity_roundtrip(self, tmp_path: Path):
        """Verify byte-for-byte parity between native and GARbro bridge when available."""
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge assemblies not available.")

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        payloads = {
            "hello.txt": b"Hello from ARC0/WILL!",
            "tone.wav": b"RIFF" + b"\x01\x02\x03\x04" * 8,
        }
        for name, content in payloads.items():
            (src_dir / name).write_bytes(content)

        arc_path = tmp_path / "parity.arc"
        garex.create_archive(
            arc_path,
            list(payloads.keys()),
            base_dir=src_dir,
            format="ARC0/WILL",
            backend="native",
        )

        bridge_arc = garex.open_archive(arc_path, backend="bridge")
        assert bridge_arc.format == "ARC0/WILL"
        b_dest = tmp_path / "bridge_out"
        bridge_arc.extract_all(b_dest)
        for name, expected in payloads.items():
            assert _sha256((b_dest / name).read_bytes()) == _sha256(expected)
