"""Integration and hardening tests for pure-Python An*tique DAT/ACHV decoder and creator."""

from __future__ import annotations

import dataclasses
import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

ACHV_MAGIC = b"ACHV"
HEADER_SIZE = 0x14
ENTRY_SIZE = 0x10


def _build_achv(
    entries: list[tuple[str, bytes]],
    *,
    encoding: str = "cp932",
) -> bytes:
    """Build a valid synthetic DAT/ACHV archive."""
    count = len(entries)
    encoded_names = [name.encode(encoding) + b"\x00" for name, _ in entries]
    names_blob = b"".join(encoded_names)
    names_length = len(names_blob)
    data_start = HEADER_SIZE + count * ENTRY_SIZE + names_length

    header = struct.pack("<4sIIiI", ACHV_MAGIC, 0, 0, count, names_length)
    index = bytearray()
    payloads = bytearray()

    cursor = data_start
    for _name, data in entries:
        index += struct.pack("<IIII", cursor, len(data), 0, 0)
        payloads += data
        cursor += len(data)

    return header + bytes(index) + names_blob + bytes(payloads)


def _build_raw_achv(
    count: int,
    names_length: int,
    records: list[tuple[int, int]],
    names_blob: bytes = b"",
    payload: bytes = b"",
    *,
    magic: bytes = ACHV_MAGIC,
) -> bytes:
    """Build an ACHV archive with arbitrary (possibly corrupt) fields."""
    header = struct.pack("<4sIIiI", magic, 0, 0, count, names_length)
    index = bytearray()
    for offset, size in records:
        index += struct.pack("<IIII", offset, size, 0, 0)
    return header + bytes(index) + names_blob + payload


class TestNativeDatAchv:
    """Test suite for An*tique DAT/ACHV native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("DAT/ACHV")
        assert fmt is not None
        assert fmt.tag == "DAT/ACHV"
        assert fmt.extensions == ("dat",)
        assert fmt.can_write is True
        assert get_native_format("ACHV") is fmt
        assert get_native_format("ANTIQUE/DAT") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/ACHV")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong magic
        wrong_magic = tmp_path / "wrong.dat"
        wrong_magic.write_bytes(
            _build_raw_achv(1, 6, [(0x2A, 4)], b"a.bin\x00", b"1234", magic=b"NOPE")
        )
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Random bytes
        rand_file = tmp_path / "random.dat"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 20 bytes)
        tiny_file = tmp_path / "tiny.dat"
        tiny_file.write_bytes(b"ACHV\x00\x00\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.dat"
        zero_count.write_bytes(_build_raw_achv(0, 0, []))
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Negative count
        neg_count = tmp_path / "neg.dat"
        neg_count.write_bytes(_build_raw_achv(-1, 0, []))
        with BinaryReader.open_file(neg_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.dat"
        huge_count.write_bytes(_build_raw_achv(0x40000, 0x80000, []))
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Names length too small for count non-empty C-strings (< count * 2)
        short_names = tmp_path / "short_names.dat"
        short_names.write_bytes(_build_raw_achv(2, 2, [(0x36, 0), (0x36, 0)], b"\x00\x00"))
        with BinaryReader.open_file(short_names) as reader:
            assert not fmt.probe(reader)

        # Index table truncated past EOF
        trunc_idx = tmp_path / "trunc_idx.dat"
        trunc_idx.write_bytes(_build_raw_achv(4, 8, [(0x5C, 4)]))
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # Names table extends past EOF
        trunc_names = tmp_path / "trunc_names.dat"
        trunc_names.write_bytes(_build_raw_achv(1, 50, [(0x56, 4)], b"a.bin\x00", b"1234"))
        with BinaryReader.open_file(trunc_names) as reader:
            assert not fmt.probe(reader)

        # First entry out of bounds
        bad_entry = tmp_path / "bad_entry.dat"
        bad_entry.write_bytes(_build_raw_achv(1, 6, [(0x2A, 999)], b"a.bin\x00", b"1234"))
        with BinaryReader.open_file(bad_entry) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        png_data = b"\x89PNG\r\n\x1a\n" + b"img-payload"
        ogg_data = b"OggS" + b"\x00\x01\x02\x03" * 5
        empty_data = b""
        jp_name = "背景.bmp"
        jp_data = b"BM" + b"\x00" * 16

        arc_path = tmp_path / "sample.dat"
        arc_path.write_bytes(
            _build_achv(
                [
                    ("title.png", png_data),
                    ("bgm.ogg", ogg_data),
                    ("empty.txt", empty_data),
                    (jp_name, jp_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/ACHV"
            assert len(arc) == 4
            entries = arc.entries()

            assert [e.name for e in entries] == ["title.png", "bgm.ogg", "empty.txt", jp_name]
            assert entries[0].type == "image"
            assert entries[1].type == "audio"
            assert entries[2].type == "script"
            assert entries[3].type == "image"

            assert arc.read("title.png") == png_data
            assert arc.read("bgm.ogg") == ogg_data
            assert arc.read("empty.txt") == empty_data
            assert arc.read(jp_name) == jp_data

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_data = b"Alpha ACHV payload 12345"
        b_data = b"Beta binary \x00\x01\x02\x03\xfe\xff"
        c_data = b""
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "beta.bin").write_bytes(b_data)
        (src_dir / "empty.dat").write_bytes(c_data)

        arc_path = tmp_path / "created.dat"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "beta.bin", "empty.dat"],
            base_dir=src_dir,
            format="ACHV",
            backend="native",
        ) as created:
            assert created.format == "DAT/ACHV"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/ACHV"
            assert [e.name for e in arc.entries()] == ["alpha.txt", "beta.bin", "empty.dat"]
            assert arc.read("alpha.txt") == a_data
            assert arc.read("beta.bin") == b_data
            assert arc.read("empty.dat") == c_data

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/ACHV")
        assert fmt is not None

        # Wrong magic directly to list_entries
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(
            _build_raw_achv(1, 6, [(0x2A, 4)], b"a.bin\x00", b"abcd", magic=b"XXXX")
        )
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Truncated header
        short_hdr = tmp_path / "short.dat"
        short_hdr.write_bytes(b"ACHV\x00\x00")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Insane count
        insane_cnt = tmp_path / "insane.dat"
        insane_cnt.write_bytes(_build_raw_achv(0x50000, 0xA0000, []))
        with BinaryReader.open_file(insane_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, insane_cnt)

        # Offset overlaps metadata / names table
        overlap = tmp_path / "overlap.dat"
        overlap.write_bytes(_build_raw_achv(1, 6, [(HEADER_SIZE, 4)], b"a.bin\x00", b"1234"))
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Offset + size extends beyond EOF
        oob = tmp_path / "oob.dat"
        oob.write_bytes(_build_raw_achv(1, 6, [(0x2A, 100)], b"a.bin\x00", b"short"))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Unterminated name string
        unterm = tmp_path / "unterm.dat"
        unterm.write_bytes(_build_raw_achv(1, 5, [(0x29, 4)], b"abcde", b"1234"))
        with BinaryReader.open_file(unterm) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, unterm)

        # Empty entry name
        empty_name = tmp_path / "empty_name.dat"
        empty_name.write_bytes(_build_raw_achv(1, 2, [(0x26, 4)], b"\x00x", b"1234"))
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # read_entry out-of-bounds
        valid_path = tmp_path / "valid.dat"
        valid_path.write_bytes(_build_achv([("ok.bin", b"1234")]))
        with BinaryReader.open_file(valid_path) as reader:
            _, entries = fmt.list_entries(reader, valid_path)
            bad = dataclasses.replace(entries[0], size=9999)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad)

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/ACHV")
        assert fmt is not None

        out = tmp_path / "invalid.dat"
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity payload A"
        p1 = b"bridge parity payload B" * 4
        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(_build_achv([("first.txt", p0), ("second.bin", p1)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "DAT/ACHV"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
