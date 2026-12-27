"""Integration and unit tests for pure-Python Silky's MFG (.mfg/.mfm/.mfs) archive decoder."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.mfg import MfgFormat
from garex.errors import CorruptArchiveError


def _build_mfg(entries: list[tuple[str, bytes]], encoding: str = "cp932") -> bytes:
    """Helper to construct a synthetic Silky's ALPF/MFG archive."""
    count = len(entries)
    header = struct.pack("<4si", b"ALPF", count)
    index_size = count * 0x14
    offset = 8 + index_size

    index_buf = bytearray()
    payload_buf = bytearray()
    for name, data in entries:
        raw_name = name.encode(encoding)
        if len(raw_name) > 0x10:
            raise ValueError(f"MFG entry name exceeds 16 bytes: {name!r}")
        padded_name = raw_name.ljust(0x10, b"\x00")
        index_buf.extend(struct.pack("<16sI", padded_name, offset))
        payload_buf.extend(data)
        offset += len(data)

    return header + bytes(index_buf) + bytes(payload_buf)


class TestNativeMfg:
    """Test suite for Silky's MFG (ALPF) native archive format."""

    def test_format_metadata(self) -> None:
        fmt = MfgFormat()
        assert fmt.tag == "MFG"
        assert fmt.extensions == ("mfg", "mfm", "mfs")
        assert fmt.aliases == ("MFG/SILKY",)
        assert fmt.can_write is False

    def test_probe_invalid_signature(self, tmp_path: Path) -> None:
        fmt = MfgFormat()
        bad = tmp_path / "bad.mfg"
        bad.write_bytes(b"NOPE" + struct.pack("<i", 1) + b"a.bin".ljust(16, b"\x00") + struct.pack("<I", 28))
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

    def test_probe_truncated_header(self, tmp_path: Path) -> None:
        fmt = MfgFormat()
        short = tmp_path / "short.mfg"
        short.write_bytes(b"ALPF\x01")
        with BinaryReader.open_file(short) as reader:
            assert fmt.probe(reader) is False

    def test_probe_invalid_count(self, tmp_path: Path) -> None:
        fmt = MfgFormat()
        for count in (0, -1, 0x100000):
            bad = tmp_path / f"bad_{count}.mfg"
            bad.write_bytes(struct.pack("<4si", b"ALPF", count) + b"\x00" * 32)
            with BinaryReader.open_file(bad) as reader:
                assert fmt.probe(reader) is False

    def test_probe_truncated_index(self, tmp_path: Path) -> None:
        fmt = MfgFormat()
        bad = tmp_path / "trunc_idx.mfg"
        bad.write_bytes(struct.pack("<4si", b"ALPF", 5) + b"a.txt".ljust(16, b"\x00") + struct.pack("<I", 108))
        with BinaryReader.open_file(bad) as reader:
            assert fmt.probe(reader) is False

    def test_open_list_and_read_synthetic_mfg(self, tmp_path: Path) -> None:
        txt_data = b"Silky's MFG script payload\r\n"
        png_data = b"\x89PNG\r\n\x1a\n" + bytes(range(48))
        empty_data = b""

        arc_path = tmp_path / "data.mfg"
        arc_path.write_bytes(
            _build_mfg(
                [
                    ("script01.txt", txt_data),
                    ("empty.bin", empty_data),
                    ("title.png", png_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MFG"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == ["script01.txt", "empty.bin", "title.png"]
            assert [e.size for e in entries] == [len(txt_data), 0, len(png_data)]
            assert entries[0].type == "script"
            assert entries[2].type == "image"
            assert arc.read("script01.txt") == txt_data
            assert arc.read("empty.bin") == empty_data
            assert arc.read("title.png") == png_data

        # Optional bridge differential check when bridge backend is available
        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert len(bridge_arc) == 3
                assert bridge_arc.read("script01.txt") == txt_data
                assert (
                    hashlib.sha256(bridge_arc.read("title.png")).hexdigest()
                    == hashlib.sha256(png_data).hexdigest()
                )
        except Exception:
            pass

    @pytest.mark.parametrize("ext", ["mfg", "mfm", "mfs"])
    def test_supported_extensions(self, tmp_path: Path, ext: str) -> None:
        payload = b"hello world"
        arc_path = tmp_path / f"sample.{ext}"
        arc_path.write_bytes(_build_mfg([("hello.txt", payload)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "MFG"
            assert arc.read("hello.txt") == payload

    def test_cp932_entry_name(self, tmp_path: Path) -> None:
        name = "背景01.bmp"
        payload = b"BM\x00\x00\x00\x00"
        arc_path = tmp_path / "jp.mfg"
        arc_path.write_bytes(_build_mfg([(name, payload)], encoding="cp932"))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.entries()[0].name == name
            assert arc.read(name) == payload

    def test_corrupt_signature_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.mfg"
        bad.write_bytes(b"BAD!" + struct.pack("<i", 1) + b"a.bin".ljust(16, b"\x00") + struct.pack("<I", 28))
        fmt = MfgFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

    def test_corrupt_count_raises(self, tmp_path: Path) -> None:
        fmt = MfgFormat()
        for count in (0, -5, 0x100000):
            bad = tmp_path / f"corrupt_cnt_{count}.mfg"
            bad.write_bytes(struct.pack("<4si", b"ALPF", count) + b"\x00" * 32)
            with BinaryReader.open_file(bad) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, bad)

    def test_corrupt_empty_name_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "empty_name.mfg"
        bad.write_bytes(struct.pack("<4si16sI", b"ALPF", 1, b"\x00" * 16, 28) + b"data")
        fmt = MfgFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

    def test_corrupt_offset_out_of_bounds_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "oob.mfg"
        bad.write_bytes(struct.pack("<4si16sI", b"ALPF", 1, b"a.bin".ljust(16, b"\x00"), 9999))
        fmt = MfgFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

    def test_corrupt_non_monotonic_offsets_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "non_mono.mfg"
        header = struct.pack("<4si", b"ALPF", 2)
        idx0 = struct.pack("<16sI", b"a.bin".ljust(16, b"\x00"), 60)
        idx1 = struct.pack("<16sI", b"b.bin".ljust(16, b"\x00"), 50)
        bad.write_bytes(header + idx0 + idx1 + b"\x00" * 32)
        fmt = MfgFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)

    def test_corrupt_truncated_index_raises(self, tmp_path: Path) -> None:
        bad = tmp_path / "trunc.mfg"
        bad.write_bytes(struct.pack("<4si", b"ALPF", 10) + b"\x00" * 20)
        fmt = MfgFormat()
        with BinaryReader.open_file(bad) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad)
