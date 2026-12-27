"""Integration and unit tests for pure-Python Tanaka Tatsuhiro VPK1/VPK0 (.vpk) archive format."""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError, UnsupportedFormatError

HEADER_SIZE = 0x20
VPK1_ENTRY_SIZE = 0x14
VPK0_ENTRY_SIZE = 0x10
VPK1_MAGIC = b"VPK1"
VPK0_MAGIC = b"VPK0"


def _build_vpk1(
    entries: list[tuple[str, int, int, int, bytes]],
    *,
    extra_index_pad: int = 0,
) -> bytes:
    """Construct a synthetic Tanaka Tatsuhiro VPK1 archive."""
    count = len(entries)
    index_size = count * VPK1_ENTRY_SIZE + extra_index_pad
    data_offset = HEADER_SIZE + index_size

    index_buf = bytearray(index_size)
    payload = bytearray()
    offset = data_offset

    for i, (prefix, n1, n2, n3, data) in enumerate(entries):
        raw_name = prefix.encode("cp932")
        if not raw_name or len(raw_name) > 4:
            raise ValueError(f"VPK1 prefix must be 1..4 bytes, got {prefix!r}")
        padded_name = raw_name.ljust(4, b"\x00")
        struct.pack_into(
            "<4sHHIII",
            index_buf,
            i * VPK1_ENTRY_SIZE,
            padded_name,
            n1,
            n2,
            n3,
            offset,
            len(data),
        )
        payload.extend(data)
        offset += len(data)

    total_size = offset
    data_size = total_size - index_size
    header = struct.pack("<4sIiI16s", VPK1_MAGIC, data_size, count, index_size, b"\x00" * 16)
    return header + bytes(index_buf) + bytes(payload)


def _build_vpk0(entries: list[tuple[str, int, int, bytes]]) -> bytes:
    """Construct a synthetic Tanaka Tatsuhiro VPK0 archive."""
    count = len(entries)
    index_size = count * VPK0_ENTRY_SIZE
    data_offset = HEADER_SIZE + index_size

    index_buf = bytearray(index_size)
    payload = bytearray()
    offset = data_offset

    for i, (prefix, n1, n2, data) in enumerate(entries):
        raw_name = prefix.encode("cp932")
        if not raw_name or len(raw_name) > 2:
            raise ValueError(f"VPK0 prefix must be 1..2 bytes, got {prefix!r}")
        padded_name = raw_name.ljust(2, b"\x00")
        struct.pack_into(
            "<2sHIII",
            index_buf,
            i * VPK0_ENTRY_SIZE,
            padded_name,
            n1,
            n2,
            offset,
            len(data),
        )
        payload.extend(data)
        offset += len(data)

    total_size = offset
    data_size = total_size - index_size
    header = struct.pack("<4sIiI16s", VPK0_MAGIC, data_size, count, index_size, b"\x00" * 16)
    return header + bytes(index_buf) + bytes(payload)


def _make_wav_stub(marker: bytes) -> bytes:
    """Build a small RIFF/WAVE-shaped test payload."""
    body = b"WAVEfmt " + marker
    return b"RIFF" + struct.pack("<I", len(body)) + body


class TestNativeVpk1:
    """Test suite for Tanaka Tatsuhiro VPK1/VPK0 native archive format."""

    def test_format_registration_and_aliases(self) -> None:
        fmt = get_native_format("VPK1")
        assert fmt is not None
        assert fmt.tag == "VPK1"
        assert fmt.extensions == ("vpk",)
        assert fmt.aliases == ("TANAKA/VPK1",)
        assert fmt.can_write is True
        assert get_native_format("TANAKA/VPK1") is fmt
        assert get_native_format("tanaka/vpk1") is fmt
        assert get_native_format("vpk1") is fmt

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("VPK1")
        assert fmt is not None

        vpk1_bytes = _build_vpk1([("VO01", 1, 2, 3, _make_wav_stub(b"1234"))])
        vpk0_bytes = _build_vpk0([("AB", 1, 2, _make_wav_stub(b"5678"))])

        with BinaryReader(vpk1_bytes) as reader:
            assert fmt.probe(reader) is True
        with BinaryReader(vpk0_bytes) as reader:
            assert fmt.probe(reader) is True

        # Wrong magic
        with BinaryReader(b"NOPE" + vpk1_bytes[4:]) as reader:
            assert fmt.probe(reader) is False

        # Truncated header
        with BinaryReader(b"VPK1\x00\x00\x00\x00") as reader:
            assert fmt.probe(reader) is False

        # Mismatched data_size + index_size != file_size
        bad_total = bytearray(vpk1_bytes)
        struct.pack_into("<I", bad_total, 4, 9999)
        with BinaryReader(bytes(bad_total)) as reader:
            assert fmt.probe(reader) is False

        # Zero count
        zero_count = bytearray(HEADER_SIZE + VPK1_ENTRY_SIZE + 8)
        struct.pack_into(
            "<4sIiI", zero_count, 0, VPK1_MAGIC, HEADER_SIZE + 8, 0, VPK1_ENTRY_SIZE
        )
        with BinaryReader(bytes(zero_count)) as reader:
            assert fmt.probe(reader) is False

        # Entry count exceeding index_size capacity
        too_many = bytearray(HEADER_SIZE + VPK1_ENTRY_SIZE + 8)
        struct.pack_into(
            "<4sIiI", too_many, 0, VPK1_MAGIC, HEADER_SIZE + 8, 2, VPK1_ENTRY_SIZE
        )
        with BinaryReader(bytes(too_many)) as reader:
            assert fmt.probe(reader) is False

        # Random bytes
        rand_path = tmp_path / "random.vpk"
        rand_path.write_bytes(bytes((i * 41) % 256 for i in range(128)))
        with BinaryReader.open_file(rand_path) as reader:
            assert fmt.probe(reader) is False

    def test_synthetic_vpk1_open_list_read(self, tmp_path: Path) -> None:
        clip1 = _make_wav_stub(b"alpha-voice")
        clip2 = _make_wav_stub(b"beta-voice!")
        clip3 = b""
        arc_path = tmp_path / "voice1.vpk"
        arc_path.write_bytes(
            _build_vpk1(
                [
                    ("AK", 1, 2, 3, clip1),
                    ("HERO", 12, 5, 42, clip2),
                    ("ZERO", 0, 0, 7, clip3),
                ],
                extra_index_pad=8,
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "VPK1"
            assert len(arc) == 3
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "AK_01_2_003.wav",
                "HERO_12_5_042.wav",
                "ZERO_00_0_007.wav",
            ]
            assert all(e.type == "audio" for e in entries)
            assert all(e.packed_size is None for e in entries)
            assert entries[0].offset == HEADER_SIZE + 3 * VPK1_ENTRY_SIZE + 8
            assert entries[0].size == len(clip1)
            assert entries[1].size == len(clip2)
            assert entries[2].size == 0

            assert arc.read("AK_01_2_003.wav") == clip1
            assert arc.read("HERO_12_5_042.wav") == clip2
            assert arc.read("ZERO_00_0_007.wav") == clip3

    def test_synthetic_vpk0_open_list_read(self, tmp_path: Path) -> None:
        clip1 = _make_wav_stub(b"vpk0-one")
        clip2 = _make_wav_stub(b"vpk0-two")
        arc_path = tmp_path / "voice0.vpk"
        arc_path.write_bytes(
            _build_vpk0(
                [
                    ("A", 3, 9, clip1),
                    ("SE", 15, 102, clip2),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "VPK1"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "A_03_009.wav",
                "SE_15_102.wav",
            ]
            assert arc.read("A_03_009.wav") == clip1
            assert arc.read("SE_15_102.wav") == clip2

    def test_create_and_read_roundtrip_canonical_names(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_bytes = _make_wav_stub(b"first-clip")
        b_bytes = _make_wav_stub(b"second-clip")
        (src_dir / "VO_01_2_003.wav").write_bytes(a_bytes)
        (src_dir / "HERO_10_4_099.wav").write_bytes(b_bytes)

        arc_path = tmp_path / "created.vpk"
        with garex.create_archive(
            arc_path,
            ["VO_01_2_003.wav", "HERO_10_4_099.wav"],
            base_dir=src_dir,
            format="VPK1",
            backend="native",
        ) as created:
            assert created.format == "VPK1"
            assert len(created) == 2

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "VPK1"
            assert [e.name for e in arc.entries()] == [
                "VO_01_2_003.wav",
                "HERO_10_4_099.wav",
            ]
            assert arc.read("VO_01_2_003.wav") == a_bytes
            assert arc.read("HERO_10_4_099.wav") == b_bytes

    def test_create_and_read_roundtrip_arbitrary_names(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src_misc"
        src_dir.mkdir()

        a_bytes = _make_wav_stub(b"misc-a")
        b_bytes = _make_wav_stub(b"misc-b")
        (src_dir / "sample_one.wav").write_bytes(a_bytes)
        (src_dir / "sample_two.wav").write_bytes(b_bytes)

        arc_path = tmp_path / "misc.vpk"
        with garex.create_archive(
            arc_path,
            ["sample_one.wav", "sample_two.wav"],
            base_dir=src_dir,
            format="VPK1",
            backend="native",
        ) as created:
            assert len(created) == 2

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "samp_00_0_001.wav",
                "samp_00_0_002.wav",
            ]
            assert arc.read("samp_00_0_001.wav") == a_bytes
            assert arc.read("samp_00_0_002.wav") == b_bytes

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("VPK1")
        assert fmt is not None

        with pytest.raises(ValueError):
            with open(tmp_path / "empty.vpk", "wb") as out:
                fmt.create(out, [], base_dir=tmp_path)

        empty_src = tmp_path / "zero.wav"
        empty_src.write_bytes(b"")
        with pytest.raises(ValueError):
            with open(tmp_path / "zero_payload.vpk", "wb") as out:
                fmt.create(out, ["zero.wav"], base_dir=tmp_path)

    def test_corrupt_bounds_raise_corrupt_archive_error(self, tmp_path: Path) -> None:
        fmt = get_native_format("VPK1")
        assert fmt is not None

        # Truncated header
        p1 = tmp_path / "trunc.vpk"
        p1.write_bytes(b"VPK1\x01\x02")
        with BinaryReader.open_file(p1) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p1)

        # Bad magic
        p2 = tmp_path / "bad_magic.vpk"
        p2.write_bytes(struct.pack("<4sIiI16s", b"BAD!", 40, 1, 20, b"\x00" * 16) + b"\x00" * 28)
        with BinaryReader.open_file(p2) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p2)

        # Invalid counts
        for label, count in (("zero", 0), ("neg", -1), ("huge", 0x40000)):
            p = tmp_path / f"{label}.vpk"
            p.write_bytes(struct.pack("<4sIiI16s", VPK1_MAGIC, 40, count, 20, b"\x00" * 16) + b"\x00" * 28)
            with BinaryReader.open_file(p) as reader:
                with pytest.raises(CorruptArchiveError):
                    fmt.list_entries(reader, p)

        # Empty name in index
        empty_name = bytearray(HEADER_SIZE + VPK1_ENTRY_SIZE + 4)
        struct.pack_into(
            "<4sIiI16s", empty_name, 0, VPK1_MAGIC, HEADER_SIZE + 4, 1, VPK1_ENTRY_SIZE, b"\x00" * 16
        )
        struct.pack_into("<4sHHIII", empty_name, HEADER_SIZE, b"\x00\x00\x00\x00", 1, 2, 3, HEADER_SIZE + VPK1_ENTRY_SIZE, 4)
        p_name = tmp_path / "empty_name.vpk"
        p_name.write_bytes(bytes(empty_name))
        with BinaryReader.open_file(p_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_name)

        # Entry overlapping index
        overlap = bytearray(_build_vpk1([("OK", 1, 2, 3, b"abcd")]))
        struct.pack_into("<I", overlap, HEADER_SIZE + 12, 0x10)
        p_ov = tmp_path / "overlap.vpk"
        p_ov.write_bytes(bytes(overlap))
        with BinaryReader.open_file(p_ov) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_ov)

        # Entry extending past EOF
        past_eof = bytearray(_build_vpk1([("OK", 1, 2, 3, b"abcd")]))
        struct.pack_into("<I", past_eof, HEADER_SIZE + 16, 100)
        p_eof = tmp_path / "past_eof.vpk"
        p_eof.write_bytes(bytes(past_eof))
        with BinaryReader.open_file(p_eof) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_eof)

        # Zero index_size
        no_idx = struct.pack("<4sIiI16s", VPK1_MAGIC, 36, 1, 0, b"\x00" * 16) + b"abcd"
        p_noidx = tmp_path / "no_idx.vpk"
        p_noidx.write_bytes(no_idx)
        with BinaryReader.open_file(p_noidx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, p_noidx)

    @pytest.mark.bridge
    def test_bridge_parity_vpk1(self, tmp_path: Path) -> None:
        clip1 = _make_wav_stub(b"bridge-vpk1-clip-1")
        clip2 = _make_wav_stub(b"bridge-vpk1-clip-2")
        arc_path = tmp_path / "parity1.vpk"
        arc_path.write_bytes(
            _build_vpk1(
                [
                    ("AK", 1, 2, 3, clip1),
                    ("HERO", 12, 5, 42, clip2),
                ]
            )
        )

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "VPK1"
                assert [e.name for e in bridge_arc.entries()] == [
                    "AK_01_2_003.wav",
                    "HERO_12_5_042.wav",
                ]
                assert (
                    hashlib.sha256(bridge_arc.read("AK_01_2_003.wav")).hexdigest()
                    == hashlib.sha256(clip1).hexdigest()
                )
                assert (
                    hashlib.sha256(bridge_arc.read("HERO_12_5_042.wav")).hexdigest()
                    == hashlib.sha256(clip2).hexdigest()
                )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not support VPK1 in this environment")

    @pytest.mark.bridge
    def test_bridge_parity_vpk0(self, tmp_path: Path) -> None:
        clip1 = _make_wav_stub(b"bridge-vpk0-clip-1")
        arc_path = tmp_path / "parity0.vpk"
        arc_path.write_bytes(_build_vpk0([("SE", 4, 17, clip1)]))

        try:
            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                assert bridge_arc.format == "VPK1"
                assert [e.name for e in bridge_arc.entries()] == ["SE_04_017.wav"]
                assert (
                    hashlib.sha256(bridge_arc.read("SE_04_017.wav")).hexdigest()
                    == hashlib.sha256(clip1).hexdigest()
                )
        except UnsupportedFormatError:
            pytest.skip("GARbro bridge does not support VPK0 in this environment")
