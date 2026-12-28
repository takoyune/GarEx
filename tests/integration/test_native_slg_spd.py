"""Integration and differential tests for pure-Python SLG SPD/SLG archive decoder."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError


def _build_spd_and_spl(entries: list[tuple[str, bytes]], align: int = 0x10) -> tuple[bytes, bytes]:
    """Build synthetic SPD archive bytes and companion SPL index matching GARbro ArcSPD.cs."""
    count = len(entries)
    index_offset = 0x20
    names_offset = index_offset + count * 0x10

    names_buf = bytearray()
    name_offsets: list[int] = []
    for name, _ in entries:
        name_offsets.append(names_offset + len(names_buf))
        names_buf.extend(name.encode("cp932"))
        names_buf.append(0)

    spl_header = bytearray(0x20)
    spl_header[0:4] = b"SFP\x00"
    struct.pack_into("<I", spl_header, 0x0C, align)

    spl_index = bytearray()
    spd_data = bytearray()

    for (name, payload), name_off in zip(entries, name_offsets):
        block_offset = len(spd_data) // align
        assert len(spd_data) % align == 0
        spl_index.extend(struct.pack("<IIII", name_off, len(payload), block_offset, 0))
        spd_data.extend(payload)
        rem = len(spd_data) % align
        if rem:
            spd_data.extend(b"\x00" * (align - rem))

    spl_bytes = bytes(spl_header) + bytes(spl_index) + bytes(names_buf)
    return bytes(spd_data), spl_bytes


class TestNativeSlgSpd:
    """Test suite for SLG SPD/SLG native format decoder."""

    def test_format_registration(self):
        fmt = get_native_format("SPD/SLG")
        assert fmt is not None
        assert fmt.tag == "SPD/SLG"
        assert "spd" in fmt.extensions
        assert fmt.aliases == ()
        assert fmt.can_write is False

    def test_probe_rejects_spl_and_missing_companion_and_bad_sig(self, tmp_path: Path):
        fmt = get_native_format("SPD/SLG")
        assert fmt is not None

        # Opening an .SPL file directly must be rejected
        spd_bytes, spl_bytes = _build_spd_and_spl([("voice01.wav", b"RIFF1234")])
        spl_path = tmp_path / "audio.SPL"
        spl_path.write_bytes(spl_bytes)
        with BinaryReader.open_file(spl_path) as reader:
            assert fmt.probe(reader) is False

        # Missing companion .SPL must be rejected
        orphan_spd = tmp_path / "orphan.spd"
        orphan_spd.write_bytes(spd_bytes)
        with BinaryReader.open_file(orphan_spd) as reader:
            assert fmt.probe(reader) is False

        # Invalid signature in .SPL must be rejected
        bad_spd = tmp_path / "badsig.spd"
        bad_spl = tmp_path / "badsig.SPL"
        bad_spd.write_bytes(spd_bytes)
        bad_spl.write_bytes(b"NOPE" + spl_bytes[4:])
        with BinaryReader.open_file(bad_spd) as reader:
            assert fmt.probe(reader) is False

        # Truncated .SPL must be rejected
        trunc_spd = tmp_path / "trunc.spd"
        trunc_spl = tmp_path / "trunc.SPL"
        trunc_spd.write_bytes(spd_bytes)
        trunc_spl.write_bytes(b"SFP\x00" + b"\x00" * 16)
        with BinaryReader.open_file(trunc_spd) as reader:
            assert fmt.probe(reader) is False

        # In-memory reader without path must be rejected cleanly
        mem_reader = BinaryReader(spd_bytes, name="mem.spd")
        assert fmt.probe(mem_reader) is False

    def test_corrupt_bounds_raise(self, tmp_path: Path):
        fmt = get_native_format("SPD/SLG")
        assert fmt is not None

        # Zero alignment
        spd_bytes, spl_bytes = _build_spd_and_spl([("a.wav", b"DATA")], align=0x10)
        zero_align_spd = tmp_path / "zero_align.spd"
        zero_align_spl = tmp_path / "zero_align.SPL"
        bad = bytearray(spl_bytes)
        struct.pack_into("<I", bad, 0x0C, 0)
        zero_align_spd.write_bytes(spd_bytes)
        zero_align_spl.write_bytes(bytes(bad))
        with BinaryReader.open_file(zero_align_spd) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_align_spd)

        # names_offset out of bounds (> spl size)
        oob_names_spd = tmp_path / "oob_names.spd"
        oob_names_spl = tmp_path / "oob_names.SPL"
        bad = bytearray(spl_bytes)
        struct.pack_into("<I", bad, 0x20, 0xFFFF)
        oob_names_spd.write_bytes(spd_bytes)
        oob_names_spl.write_bytes(bytes(bad))
        with BinaryReader.open_file(oob_names_spd) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_names_spd)

        # names_offset <= index_offset (count == 0)
        zero_count_spd = tmp_path / "zero_count.spd"
        zero_count_spl = tmp_path / "zero_count.SPL"
        bad = bytearray(spl_bytes)
        struct.pack_into("<I", bad, 0x20, 0x20)
        zero_count_spd.write_bytes(spd_bytes)
        zero_count_spl.write_bytes(bytes(bad))
        with BinaryReader.open_file(zero_count_spd) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, zero_count_spd)

        # Entry payload extends past SPD EOF
        oob_entry_spd = tmp_path / "oob_entry.spd"
        oob_entry_spl = tmp_path / "oob_entry.SPL"
        bad = bytearray(spl_bytes)
        struct.pack_into("<I", bad, 0x24, 999999)
        oob_entry_spd.write_bytes(spd_bytes)
        oob_entry_spl.write_bytes(bytes(bad))
        with BinaryReader.open_file(oob_entry_spd) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_entry_spd)

        # Empty/whitespace filename
        empty_name_spd = tmp_path / "empty_name.spd"
        empty_name_spl = tmp_path / "empty_name.SPL"
        _, empty_spl = _build_spd_and_spl([("   ", b"DATA")], align=0x10)
        empty_name_spd.write_bytes(spd_bytes)
        empty_name_spl.write_bytes(empty_spl)
        with BinaryReader.open_file(empty_name_spd) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name_spd)

    def test_synthetic_open_list_and_extract(self, tmp_path: Path):
        sample_entries = [
            ("BGM01.WAV", b"RIFF\x24\x00\x00\x00WAVEfmt " + bytes(range(32))),
            ("VOICE02.OGG", b"OggS" + b"\x01\x02\x03\x04" * 7),
            ("RAW.BIN", b"SLG_GENERIC_DATA_12345"),
            ("EMPTY.WAV", b""),
        ]
        spd_bytes, spl_bytes = _build_spd_and_spl(sample_entries, align=0x10)

        spd_path = tmp_path / "sample.spd"
        spl_path = tmp_path / "sample.SPL"
        spd_path.write_bytes(spd_bytes)
        spl_path.write_bytes(spl_bytes)

        arc = garex.open_archive(spd_path, backend="native")
        assert arc.info.format == "SPD/SLG"
        assert arc.info.backend == "native"
        assert arc.info.count == len(sample_entries)

        entries = arc.entries()
        assert [e.name for e in entries] == [name for name, _ in sample_entries]
        assert entries[0].type == "audio"
        assert entries[1].type == "audio"
        assert entries[2].type == "unknown"
        assert entries[3].size == 0

        out_dir = tmp_path / "extracted"
        arc.extract_all(out_dir)

        for name, expected in sample_entries:
            assert (out_dir / name).read_bytes() == expected

    def test_bridge_differential_parity(self, tmp_path: Path):
        sample_entries = [
            ("SE01.WAV", b"RIFF" + b"SE_PAYLOAD_" * 5),
            ("VOICE01.OGG", b"OggS" + bytes(range(48))),
            ("DATA.BIN", b"SLG_SPD_DIFF_TEST"),
        ]
        spd_bytes, spl_bytes = _build_spd_and_spl(sample_entries, align=0x20)

        spd_path = tmp_path / "diff.spd"
        spl_path = tmp_path / "diff.SPL"
        spd_path.write_bytes(spd_bytes)
        spl_path.write_bytes(spl_bytes)

        try:
            arc_bridge = garex.open_archive(spd_path, backend="bridge")
        except Exception:
            pytest.skip("GARbro bridge backend not available in this environment.")

        arc_native = garex.open_archive(spd_path, backend="native")
        native_entries = arc_native.entries()
        bridge_entries = arc_bridge.entries()
        assert len(native_entries) == len(bridge_entries)

        out_native = tmp_path / "out_native"
        out_bridge = tmp_path / "out_bridge"
        arc_native.extract_all(out_native)
        arc_bridge.extract_all(out_bridge)

        for name, _ in sample_entries:
            assert (out_native / name).read_bytes() == (out_bridge / name).read_bytes()
