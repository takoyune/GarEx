"""Integration and differential tests for pure-Python Abel DAT/FPK archive decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _build_fpk(entries: list[tuple[str, bytes]]) -> bytes:
    """Build a synthetic Abel FPK archive matching GARbro ArcFPK.cs layout."""
    count = len(entries)
    names_buf = bytearray()
    for name, _ in entries:
        names_buf.extend(name.encode("cp932"))
        names_buf.append(0)

    index_offset = 12
    names_offset = index_offset + count * 8
    data_offset = names_offset + len(names_buf)

    header = struct.pack("<4siI", b"FPK\x00", count, len(names_buf))
    index_buf = bytearray()
    data_buf = bytearray()

    current_offset = data_offset
    for _, payload in entries:
        index_buf.extend(struct.pack("<II", current_offset, len(payload)))
        data_buf.extend(payload)
        current_offset += len(payload)

    return header + bytes(index_buf) + bytes(names_buf) + bytes(data_buf)


class TestNativeAbelFpk:
    """Test suite for Abel DAT/FPK native format decoder."""

    def test_format_registration_and_alias(self):
        fmt_primary = get_native_format("DAT/FPK")
        fmt_alias = get_native_format("ABEL/FPK")
        assert fmt_primary is not None
        assert fmt_alias is fmt_primary
        assert fmt_primary.tag == "DAT/FPK"
        assert "dat" in fmt_primary.extensions
        assert fmt_primary.can_write is False

    def test_probe_invalid_signature_and_truncated(self, tmp_path: Path):
        fmt = get_native_format("DAT/FPK")
        assert fmt is not None

        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(b"NOTF" + struct.pack("<iI", 1, 8) + b"\x00" * 32)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        truncated = tmp_path / "truncated.dat"
        truncated.write_bytes(b"FPK\x00\x01")
        with BinaryReader.open_file(truncated) as reader:
            assert fmt.probe(reader) is False

        bad_bounds = tmp_path / "bad_bounds.dat"
        bad_bounds.write_bytes(b"FPK\x00" + struct.pack("<iI", 10, 100))
        with BinaryReader.open_file(bad_bounds) as reader:
            assert fmt.probe(reader) is False

    def test_corrupt_header_and_bounds_raise(self, tmp_path: Path):
        fmt = get_native_format("DAT/FPK")
        assert fmt is not None

        # Invalid count = 0
        zero_count = tmp_path / "zero.dat"
        zero_count.write_bytes(struct.pack("<4siI", b"FPK\x00", 0, 4) + b"a\x00\x00\x00")
        with BinaryReader.open_file(zero_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_count)

        # Invalid names_size >= file size
        bad_names = tmp_path / "bad_names.dat"
        bad_names.write_bytes(struct.pack("<4siI", b"FPK\x00", 1, 9999) + b"\x00" * 16)
        with BinaryReader.open_file(bad_names) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_names)

        # Entry offset + size extends beyond EOF
        oob_entry = tmp_path / "oob_entry.dat"
        names = b"test.bin\x00"
        header = struct.pack("<4siI", b"FPK\x00", 1, len(names))
        index = struct.pack("<II", 12 + 8 + len(names), 1024)
        oob_entry.write_bytes(header + index + names + b"short")
        with BinaryReader.open_file(oob_entry) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_entry)

        # Empty filename in names table
        empty_name = tmp_path / "empty_name.dat"
        names = b"\x00\x00"
        header = struct.pack("<4siI", b"FPK\x00", 1, len(names))
        index = struct.pack("<II", 12 + 8 + len(names), 4)
        empty_name.write_bytes(header + index + names + b"1234")
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # Missing null terminator in names table
        no_nul = tmp_path / "no_nul.dat"
        names = b"unterminated"
        header = struct.pack("<4siI", b"FPK\x00", 1, len(names))
        index = struct.pack("<II", 12 + 8 + len(names), 4)
        no_nul.write_bytes(header + index + names + b"1234")
        with BinaryReader.open_file(no_nul) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, no_nul)

    def test_synthetic_open_list_and_extract(self, tmp_path: Path):
        sample_entries = [
            ("BGM01.WAV", b"RIFF\x24\x00\x00\x00WAVEfmt " + bytes(range(32))),
            ("TITLE.CBF", b"CBF\x00" + b"\xAA\xBB\xCC\xDD" * 8),
            ("DATA.ALP", b"Abel ALP generic payload 12345"),
            ("EMPTY.BIN", b""),
        ]
        arc_path = tmp_path / "sample.dat"
        arc_path.write_bytes(_build_fpk(sample_entries))

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "DAT/FPK"
        assert arc.info.backend == "native"
        assert arc.info.count == len(sample_entries)

        entries = arc.entries()
        assert [e.name for e in entries] == [name for name, _ in sample_entries]
        assert entries[0].type == "audio"
        assert entries[1].type == "image"
        assert entries[2].type == "unknown"
        assert entries[3].size == 0

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        for name, expected in sample_entries:
            assert (out_dir / name).read_bytes() == expected

    def test_bridge_differential_parity(self, tmp_path: Path):
        sample_entries = [
            ("VOICE01.JCP", b"RIFF" + b"VOICE_DATA_" * 6),
            ("BG01.CBF", b"CBF\x00" + bytes(range(64))),
            ("RAW.ALP", b"ABEL_RAW_PAYLOAD"),
        ]
        arc_path = tmp_path / "diff.dat"
        arc_path.write_bytes(_build_fpk(sample_entries))

        try:
            arc_bridge = garex.open_archive(arc_path, backend="bridge")
        except Exception:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_native = garex.open_archive(arc_path, backend="native")
        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert len(native_entries) == len(bridge_entries)

        out_native = tmp_path / "out_native"
        out_bridge = tmp_path / "out_bridge"
        arc_native.extract_all(out_native)
        arc_bridge.extract_all(out_bridge)

        for name, _ in sample_entries:
            assert (out_native / name).read_bytes() == (out_bridge / name).read_bytes()
