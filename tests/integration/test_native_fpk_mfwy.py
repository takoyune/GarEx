"""Integration and unit tests for pure-Python FPK/MFWY archive decoder & creator."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _build_fpk_mfwy(
    entries: list[tuple[str, bytes]],
    *,
    extra_padding: int = 0,
    encoding: str = "cp932",
) -> bytes:
    """Build a synthetic AdvSys_T FPK/MFWY archive matching ArcAdvSysT.cs layout."""
    header_size = 0x10
    entry_size = 0x20
    name_size = 0x18
    count = len(entries)
    data_offset = header_size + count * entry_size + extra_padding

    header = struct.pack("<4siII", b"MFWY", count, data_offset, 0)
    index_buf = bytearray()
    data_buf = bytearray()

    cursor = data_offset
    for name, payload in entries:
        raw_name = name.encode(encoding)
        assert len(raw_name) <= name_size
        padded_name = raw_name.ljust(name_size, b"\x00")
        index_buf.extend(padded_name)
        index_buf.extend(struct.pack("<II", len(payload), cursor))
        data_buf.extend(payload)
        cursor += len(payload)

    return header + bytes(index_buf) + (b"\x00" * extra_padding) + bytes(data_buf)


class TestNativeFpkMfwy:
    """Test suite for AdvSys_T FPK/MFWY native format."""

    def test_format_registration_and_alias(self) -> None:
        fmt_primary = get_native_format("FPK/MFWY")
        fmt_alias = get_native_format("MFWY")
        assert fmt_primary is not None
        assert fmt_alias is fmt_primary
        assert fmt_primary.tag == "FPK/MFWY"
        assert "fpk" in fmt_primary.extensions
        assert fmt_primary.can_write is True

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("FPK/MFWY")
        assert fmt is not None

        valid = tmp_path / "valid.fpk"
        valid.write_bytes(_build_fpk_mfwy([("a.bin", b"hello")]))
        with BinaryReader.open_file(valid) as reader:
            assert fmt.probe(reader) is True

        bad_magic = tmp_path / "bad_magic.fpk"
        bad_magic.write_bytes(b"NOPE" + struct.pack("<iII", 1, 0x30, 0) + b"\x00" * 0x40)
        with BinaryReader.open_file(bad_magic) as reader:
            assert fmt.probe(reader) is False

        truncated = tmp_path / "truncated.fpk"
        truncated.write_bytes(b"MFWY\x01\x00\x00\x00")
        with BinaryReader.open_file(truncated) as reader:
            assert fmt.probe(reader) is False

        zero_count = tmp_path / "zero_count.fpk"
        zero_count.write_bytes(struct.pack("<4siII", b"MFWY", 0, 0x10, 0))
        with BinaryReader.open_file(zero_count) as reader:
            assert fmt.probe(reader) is False

        neg_count = tmp_path / "neg_count.fpk"
        neg_count.write_bytes(struct.pack("<4siII", b"MFWY", -1, 0x10, 0))
        with BinaryReader.open_file(neg_count) as reader:
            assert fmt.probe(reader) is False

        bad_data_offset = tmp_path / "bad_data_offset.fpk"
        bad_data_offset.write_bytes(
            struct.pack("<4siII", b"MFWY", 1, 0x20, 0) + b"a.bin".ljust(0x18, b"\x00") + struct.pack("<II", 4, 0x20) + b"test"
        )
        with BinaryReader.open_file(bad_data_offset) as reader:
            assert fmt.probe(reader) is False

        data_offset_eof = tmp_path / "data_offset_eof.fpk"
        data_offset_eof.write_bytes(struct.pack("<4siII", b"MFWY", 1, 0x999, 0) + b"\x00" * 0x20)
        with BinaryReader.open_file(data_offset_eof) as reader:
            assert fmt.probe(reader) is False

        empty_name = tmp_path / "empty_name.fpk"
        empty_name.write_bytes(
            struct.pack("<4siII", b"MFWY", 1, 0x30, 0) + (b"\x00" * 0x18) + struct.pack("<II", 4, 0x30) + b"1234"
        )
        with BinaryReader.open_file(empty_name) as reader:
            assert fmt.probe(reader) is False

        bad_entry_offset = tmp_path / "bad_entry_offset.fpk"
        bad_entry_offset.write_bytes(
            struct.pack("<4siII", b"MFWY", 1, 0x40, 0)
            + b"a.bin".ljust(0x18, b"\x00")
            + struct.pack("<II", 4, 0x30)
            + b"\x00" * 0x10
            + b"1234"
        )
        with BinaryReader.open_file(bad_entry_offset) as reader:
            assert fmt.probe(reader) is False

    def test_corrupt_header_and_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("FPK/MFWY")
        assert fmt is not None

        # Truncated header
        trunc = tmp_path / "trunc.fpk"
        trunc.write_bytes(b"MFWY\x01")
        with BinaryReader.open_file(trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc)

        # Bad magic
        bad_magic = tmp_path / "bad_magic.fpk"
        bad_magic.write_bytes(struct.pack("<4siII", b"XXXX", 1, 0x30, 0) + b"\x00" * 0x20)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Invalid count = 0
        zero = tmp_path / "zero.fpk"
        zero.write_bytes(struct.pack("<4siII", b"MFWY", 0, 0x10, 0))
        with BinaryReader.open_file(zero) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero)

        # data_offset smaller than header + index
        small_data_off = tmp_path / "small_data_off.fpk"
        small_data_off.write_bytes(struct.pack("<4siII", b"MFWY", 2, 0x30, 0) + b"\x00" * 0x40)
        with BinaryReader.open_file(small_data_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, small_data_off)

        # data_offset beyond EOF
        big_data_off = tmp_path / "big_data_off.fpk"
        big_data_off.write_bytes(struct.pack("<4siII", b"MFWY", 1, 0x200, 0) + b"\x00" * 0x20)
        with BinaryReader.open_file(big_data_off) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, big_data_off)

        # Entry offset < data_offset
        overlap = tmp_path / "overlap.fpk"
        overlap.write_bytes(
            struct.pack("<4siII", b"MFWY", 1, 0x40, 0)
            + b"x.dat".ljust(0x18, b"\x00")
            + struct.pack("<II", 4, 0x30)
            + b"\x00" * 0x10
            + b"abcd"
        )
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Entry extends beyond EOF
        oob = tmp_path / "oob.fpk"
        oob.write_bytes(
            struct.pack("<4siII", b"MFWY", 1, 0x30, 0)
            + b"x.dat".ljust(0x18, b"\x00")
            + struct.pack("<II", 1024, 0x30)
            + b"short"
        )
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Empty entry name
        empty = tmp_path / "empty.fpk"
        empty.write_bytes(
            struct.pack("<4siII", b"MFWY", 1, 0x30, 0)
            + (b"\x00" * 0x18)
            + struct.pack("<II", 4, 0x30)
            + b"1234"
        )
        with BinaryReader.open_file(empty) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty)

    def test_synthetic_open_list_and_extract(self, tmp_path: Path) -> None:
        sample_entries = [
            ("bg01.png", b"\x89PNG\r\n\x1a\n" + bytes(range(32))),
            ("bgm01.ogg", b"OggS" + b"\x01\x02\x03\x04" * 8),
            ("scene01.txt", b"Hello AdvSys_T\r\n"),
            ("音声.wav", b"RIFF" + b"\x00" * 24),
            ("empty.bin", b""),
        ]
        arc_path = tmp_path / "sample.fpk"
        arc_path.write_bytes(_build_fpk_mfwy(sample_entries, extra_padding=16))

        arc = garex.open_archive(arc_path, backend="native")
        assert arc.info.format == "FPK/MFWY"
        assert arc.info.backend == "native"
        assert arc.info.count == len(sample_entries)

        entries = arc.entries()
        assert [e.name for e in entries] == [name for name, _ in sample_entries]
        assert entries[0].type == "image"
        assert entries[1].type == "audio"
        assert entries[2].type == "script"
        assert entries[3].type == "audio"
        assert entries[4].size == 0

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        for name, expected in sample_entries:
            assert (out_dir / name).read_bytes() == expected

    def test_read_entry_bounds_check(self, tmp_path: Path) -> None:
        from garex.models import Entry

        fmt = get_native_format("FPK/MFWY")
        assert fmt is not None

        arc_path = tmp_path / "small.fpk"
        arc_path.write_bytes(_build_fpk_mfwy([("a.bin", b"1234")]))
        with BinaryReader.open_file(arc_path) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, Entry(name="bad", size=100, offset=0x30))
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, Entry(name="neg", size=-1, offset=0x30))

    def test_create_roundtrip(self, tmp_path: Path) -> None:
        fmt = get_native_format("FPK/MFWY")
        assert fmt is not None

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        items = [
            ("title.bmp", b"BM" + b"\x11\x22\x33\x44" * 10),
            ("se01.wav", b"RIFF" + b"WAVEfmt " + b"\x00" * 16),
            ("script.txt", b"AdvSys_T roundtrip test"),
            ("空.bin", b""),
        ]
        for name, payload in items:
            (src_dir / name).write_bytes(payload)

        out_fpk = tmp_path / "created.fpk"
        with out_fpk.open("wb") as fp:
            fmt.create(fp, [name for name, _ in items], base_dir=src_dir)

        arc = garex.open_archive(out_fpk, backend="native")
        assert arc.info.format == "FPK/MFWY"
        assert arc.info.count == len(items)

        out_dir = tmp_path / "roundtrip_out"
        arc.extract_all(out_dir)
        for name, expected in items:
            assert (out_dir / name).read_bytes() == expected

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("FPK/MFWY")
        assert fmt is not None

        out_fpk = tmp_path / "invalid.fpk"
        with out_fpk.open("wb") as fp:
            with pytest.raises(ValueError):
                fmt.create(fp, [], base_dir=tmp_path)

        long_name = "a" * 0x19 + ".bin"
        (tmp_path / long_name).write_bytes(b"data")
        with out_fpk.open("wb") as fp:
            with pytest.raises(ValueError):
                fmt.create(fp, [long_name], base_dir=tmp_path)

        with out_fpk.open("wb") as fp:
            with pytest.raises(ValueError):
                fmt.create(fp, ["   "], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_differential_parity(self, tmp_path: Path) -> None:
        sample_entries = [
            ("voice01.wav", b"RIFF" + b"VOICE_DATA_" * 6),
            ("bg01.png", b"\x89PNG\r\n\x1a\n" + bytes(range(64))),
            ("data.bin", b"ADVSYS_T_RAW_PAYLOAD"),
        ]
        arc_path = tmp_path / "diff.fpk"
        arc_path.write_bytes(_build_fpk_mfwy(sample_entries))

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
