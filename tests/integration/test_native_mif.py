"""Integration and unit tests for pure-Python BasiL MIF (.mif) archive format."""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.mif import MifFormat
from garex.errors import CorruptArchiveError


def _build_mif(entries: list[tuple[str, bytes]], encoding: str = "cp932") -> bytes:
    """Helper to construct a synthetic BasiL MIF archive."""
    count = len(entries)
    header = struct.pack("<4si", b"MIF\x00", count)
    index_size = count * 0x18
    offset = 8 + index_size

    index_buf = bytearray()
    payload_buf = bytearray()
    for name, data in entries:
        raw_name = name.encode(encoding)
        if len(raw_name) > 0x10:
            raise ValueError(f"MIF entry name exceeds 16 bytes: {name!r}")
        padded_name = raw_name.ljust(0x10, b"\x00")
        index_buf.extend(struct.pack("<16sII", padded_name, offset, len(data)))
        payload_buf.extend(data)
        offset += len(data)

    return header + bytes(index_buf) + bytes(payload_buf)


class TestNativeMif:
    """Test suite for BasiL MIF native archive format."""

    def test_format_metadata(self) -> None:
        fmt = MifFormat()
        assert fmt.tag == "MIF"
        assert fmt.extensions == ("mif",)
        assert fmt.aliases == ("BASIL/MIF",)
        assert fmt.can_write is True

    def test_probe_invalid_signature(self, tmp_path: Path) -> None:
        fmt = MifFormat()
        bad = tmp_path / "bad.mif"
        bad.write_bytes(
            struct.pack("<4si16sII", b"NOPE", 1, b"a.bin".ljust(16, b"\x00"), 32, 0)
        )
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

    def test_probe_random_bytes(self, tmp_path: Path) -> None:
        fmt = MifFormat()
        rng = tmp_path / "random.mif"
        rng.write_bytes(os.urandom(128))
        with BinaryReader.open_file(rng) as reader:
            assert fmt.probe(reader) is False

    def test_probe_truncated_header(self, tmp_path: Path) -> None:
        fmt = MifFormat()
        for size in (0, 3, 4, 7):
            short = tmp_path / f"short_{size}.mif"
            short.write_bytes(b"MIF\x00\x01\x00\x00\x00"[:size])
            with BinaryReader.open_file(short) as reader:
                assert fmt.probe(reader) is False

    def test_probe_invalid_count(self, tmp_path: Path) -> None:
        fmt = MifFormat()
        for count in (0, -1, 0x100000):
            bad = tmp_path / f"bad_{count}.mif"
            bad.write_bytes(struct.pack("<4si", b"MIF\x00", count) + b"\x00" * 48)
            with BinaryReader.open_file(bad) as reader:
                assert fmt.probe(reader) is False

    def test_probe_truncated_index(self, tmp_path: Path) -> None:
        fmt = MifFormat()
        bad = tmp_path / "trunc_idx.mif"
        bad.write_bytes(
            struct.pack("<4si16sII", b"MIF\x00", 5, b"a.txt".ljust(16, b"\x00"), 128, 0)
        )
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

    def test_probe_out_of_bounds_first_entry(self, tmp_path: Path) -> None:
        fmt = MifFormat()
        bad = tmp_path / "oob_probe.mif"
        bad.write_bytes(
            struct.pack("<4si16sII", b"MIF\x00", 1, b"a.txt".ljust(16, b"\x00"), 32, 999)
        )
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

    def test_probe_valid_mif(self, tmp_path: Path) -> None:
        fmt = MifFormat()
        arc = tmp_path / "ok.mif"
        arc.write_bytes(_build_mif([("test.txt", b"hello")]))
        with BinaryReader.open_file(arc) as reader:
            assert fmt.probe(reader) is True

    def test_open_list_and_read_synthetic_mif(self, tmp_path: Path) -> None:
        txt_data = b"BasiL MIF script payload\r\n"
        png_data = b"\x89PNG\r\n\x1a\n" + bytes(range(48))
        empty_data = b""

        arc_path = tmp_path / "data.mif"
        arc_path.write_bytes(
            _build_mif(
                [
                    ("script01.txt", txt_data),
                    ("empty.bin", empty_data),
                    ("title.png", png_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MIF"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == ["script01.txt", "empty.bin", "title.png"]
            assert [e.size for e in entries] == [len(txt_data), 0, len(png_data)]
            assert entries[0].type == "script"
            assert entries[2].type == "image"
            assert arc.read("script01.txt") == txt_data
            assert arc.read("empty.bin") == empty_data
            assert arc.read("title.png") == png_data

    def test_cp932_entry_name(self, tmp_path: Path) -> None:
        name = "背景01.bmp"
        payload = b"BM\x00\x00\x00\x00"
        arc_path = tmp_path / "jp.mif"
        arc_path.write_bytes(_build_mif([(name, payload)], encoding="cp932"))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.entries()[0].name == name
            assert arc.read(name) == payload

    def test_create_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_data = {
            "a.txt": b"first entry",
            "b.png": b"\x89PNG\r\n\x1a\n\x00\x01\x02",
            "empty.dat": b"",
        }
        for name, data in files_data.items():
            (src_dir / name).write_bytes(data)

        arc_path = tmp_path / "out.mif"
        fmt = MifFormat()
        with arc_path.open("wb") as fp:
            fmt.create(fp, list(files_data.keys()), base_dir=src_dir)

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MIF"
            assert len(arc) == len(files_data)
            for name, data in files_data.items():
                assert arc.read(name) == data

    def test_create_rejects_overlong_filename(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        long_name = "this_filename_is_way_too_long.bin"
        (src_dir / long_name).write_bytes(b"data")

        fmt = MifFormat()
        arc_path = tmp_path / "out.mif"
        with arc_path.open("wb") as fp:
            with pytest.raises(ValueError, match="16 CP932 bytes"):
                fmt.create(fp, [long_name], base_dir=src_dir)

    def test_corrupt_signature_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.mif"
        bad.write_bytes(
            struct.pack("<4si16sII", b"BAD!", 1, b"a.bin".ljust(16, b"\x00"), 32, 0)
        )
        fmt = MifFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

    def test_corrupt_truncated_header_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "trunc_hdr.mif"
        bad.write_bytes(b"MIF\x00\x01")
        fmt = MifFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

    def test_corrupt_count_raises(self, tmp_path: Path) -> None:
        fmt = MifFormat()
        for count in (0, -5, 0x100000):
            bad = tmp_path / f"corrupt_cnt_{count}.mif"
            bad.write_bytes(struct.pack("<4si", b"MIF\x00", count) + b"\x00" * 48)
            with BinaryReader.open_file(bad) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, bad)

    def test_corrupt_truncated_index_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "trunc_idx.mif"
        bad.write_bytes(struct.pack("<4si", b"MIF\x00", 10) + b"\x00" * 24)
        fmt = MifFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

    def test_corrupt_empty_name_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "empty_name.mif"
        bad.write_bytes(
            struct.pack("<4si16sII", b"MIF\x00", 1, b"\x00" * 16, 32, 4) + b"data"
        )
        fmt = MifFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

    def test_corrupt_offset_out_of_bounds_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "oob.mif"
        bad.write_bytes(
            struct.pack("<4si16sII", b"MIF\x00", 1, b"a.bin".ljust(16, b"\x00"), 9999, 4)
        )
        fmt = MifFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

    def test_corrupt_size_overflow_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "overflow.mif"
        bad.write_bytes(
            struct.pack("<4si16sII", b"MIF\x00", 1, b"a.bin".ljust(16, b"\x00"), 32, 100)
            + b"tiny"
        )
        fmt = MifFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

    @pytest.mark.bridge
    def test_bridge_parity(self, tmp_path: Path) -> None:
        txt_data = b"BasiL MIF parity script\r\n"
        bin_data = bytes(range(64))
        arc_path = tmp_path / "parity.mif"
        arc_path.write_bytes(
            _build_mif([("script.txt", txt_data), ("blob.bin", bin_data)])
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(native_arc) == len(bridge_arc)
                for entry in native_arc.entries():
                    n_data = native_arc.read(entry.name)
                    b_data = bridge_arc.read(entry.name)
                    assert hashlib.sha256(n_data).hexdigest() == hashlib.sha256(b_data).hexdigest()
