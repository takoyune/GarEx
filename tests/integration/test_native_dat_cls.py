"""Integration and hardening tests for pure-Python Lambda DAT/CLS decoder and creator."""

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

CLS_MAGIC = b"CLS_"
FILELINK_MAGIC = b"FILELINK"
TEXFILE_MAGIC = b"CLS_TEXFILE"
MIN_HEADER_SIZE = 0x1C
DEFAULT_HEADER_SIZE = 0x20
ENTRY_SIZE = 0x40
NAME_FIELD_SIZE = 0x28


def _build_cls(
    entries: list[tuple[str, bytes]],
    *,
    encoding: str = "cp932",
    header_size: int = DEFAULT_HEADER_SIZE,
) -> bytes:
    """Build a valid synthetic DAT/CLS archive."""
    count = len(entries)
    index_offset = header_size
    data_start = index_offset + count * ENTRY_SIZE

    header = struct.pack(
        "<4s8sIiII",
        CLS_MAGIC,
        FILELINK_MAGIC,
        0,
        count,
        0,
        index_offset,
    ).ljust(header_size, b"\x00")

    index = bytearray()
    payloads = bytearray()
    cursor = data_start
    for name, data in entries:
        raw_name = name.encode(encoding).ljust(NAME_FIELD_SIZE, b"\x00")
        index += struct.pack("<40sIII12s", raw_name, 0, cursor, len(data), b"\x00" * 12)
        payloads += data
        cursor += len(data)

    return header + bytes(index) + bytes(payloads)


def _build_raw_cls(
    count: int,
    index_offset: int,
    records: list[tuple[bytes, int, int]],
    payload: bytes = b"",
    *,
    magic: bytes = CLS_MAGIC,
    sub_magic: bytes = FILELINK_MAGIC,
    header_size: int = DEFAULT_HEADER_SIZE,
) -> bytes:
    """Build a DAT/CLS archive with arbitrary (possibly corrupt) fields."""
    header = struct.pack(
        "<4s8sIiII",
        magic,
        sub_magic,
        0,
        count,
        0,
        index_offset,
    ).ljust(header_size, b"\x00")

    index = bytearray()
    for raw_name, offset, size in records:
        padded = raw_name.ljust(NAME_FIELD_SIZE, b"\x00")[:NAME_FIELD_SIZE]
        index += struct.pack("<40sIII12s", padded, 0, offset, size, b"\x00" * 12)

    return header + bytes(index) + payload


class TestNativeDatCls:
    """Test suite for Lambda DAT/CLS native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("DAT/CLS")
        assert fmt is not None
        assert fmt.tag == "DAT/CLS"
        assert fmt.extensions == ("dat",)
        assert fmt.can_write is True
        assert get_native_format("LAMBDA/CLS") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/CLS")
        assert fmt is not None
        backend = NativeBackend()

        # Wrong primary magic
        wrong_magic = tmp_path / "wrong_magic.dat"
        wrong_magic.write_bytes(
            _build_raw_cls(1, 0x20, [(b"a.bin", 0x60, 4)], b"1234", magic=b"NOPE")
        )
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_magic) is None

        # Wrong sub-magic (e.g. CLS_TEXFILE image instead of CLS_FILELINK archive)
        wrong_sub = tmp_path / "wrong_sub.dat"
        wrong_sub.write_bytes(
            _build_raw_cls(1, 0x20, [(b"a.bin", 0x60, 4)], b"1234", sub_magic=b"TEXFILE\x00")
        )
        with BinaryReader.open_file(wrong_sub) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(wrong_sub) is None

        # Random bytes
        rand_file = tmp_path / "random.dat"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 0x1C bytes)
        tiny_file = tmp_path / "tiny.dat"
        tiny_file.write_bytes(b"CLS_FILELINK\x00\x00\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.dat"
        zero_count.write_bytes(_build_raw_cls(0, 0x20, []))
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Negative count
        neg_count = tmp_path / "neg.dat"
        neg_count.write_bytes(_build_raw_cls(-1, 0x20, []))
        with BinaryReader.open_file(neg_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.dat"
        huge_count.write_bytes(_build_raw_cls(0x40000, 0x20, []))
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # index_offset inside header (< 0x1C)
        bad_idx_off = tmp_path / "bad_idx_off.dat"
        bad_idx_off.write_bytes(_build_raw_cls(1, 0x08, [(b"a.bin", 0x60, 4)], b"1234"))
        with BinaryReader.open_file(bad_idx_off) as reader:
            assert not fmt.probe(reader)

        # Index table truncated past EOF
        trunc_idx = tmp_path / "trunc_idx.dat"
        trunc_idx.write_bytes(_build_raw_cls(4, 0x20, [(b"a.bin", 0x120, 4)], b"1234"))
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # First entry out of bounds
        bad_entry = tmp_path / "bad_entry.dat"
        bad_entry.write_bytes(_build_raw_cls(1, 0x20, [(b"a.bin", 0x60, 999)], b"1234"))
        with BinaryReader.open_file(bad_entry) as reader:
            assert not fmt.probe(reader)

    def test_synthetic_open_list_read(self, tmp_path: Path) -> None:
        tex_data = TEXFILE_MAGIC + b"\x00\x01\x02\x03" * 4
        png_data = b"\x89PNG\r\n\x1a\n" + b"img-payload"
        ogg_data = b"OggS" + b"\x00\x01\x02\x03" * 5
        empty_data = b""
        jp_name = "背景.bin"
        jp_data = b"BM" + b"\x00" * 16

        arc_path = tmp_path / "sample.dat"
        arc_path.write_bytes(
            _build_cls(
                [
                    ("sprite.tex", tex_data),
                    ("title.dat", png_data),
                    ("bgm.snd", ogg_data),
                    ("empty.txt", empty_data),
                    (jp_name, jp_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/CLS"
            assert len(arc) == 5
            entries = arc.entries()

            assert [e.name for e in entries] == [
                "sprite.tex",
                "title.dat",
                "bgm.snd",
                "empty.txt",
                jp_name,
            ]
            assert entries[0].type == "image"
            assert entries[1].type == "image"
            assert entries[2].type == "audio"
            assert entries[3].type == "script"
            assert entries[4].type == "image"

            assert arc.read("sprite.tex") == tex_data
            assert arc.read("title.dat") == png_data
            assert arc.read("bgm.snd") == ogg_data
            assert arc.read("empty.txt") == empty_data
            assert arc.read(jp_name) == jp_data

    def test_create_and_read_roundtrip(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()

        a_data = b"Alpha CLS payload 12345"
        b_data = TEXFILE_MAGIC + b"\x00\x01\x02\x03\xfe\xff"
        c_data = b""
        (src_dir / "alpha.txt").write_bytes(a_data)
        (src_dir / "beta.tex").write_bytes(b_data)
        (src_dir / "empty.dat").write_bytes(c_data)

        arc_path = tmp_path / "created.dat"
        with garex.create_archive(
            arc_path,
            ["alpha.txt", "beta.tex", "empty.dat"],
            base_dir=src_dir,
            format="LAMBDA/CLS",
            backend="native",
        ) as created:
            assert created.format == "DAT/CLS"
            assert len(created) == 3

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/CLS"
            assert [e.name for e in arc.entries()] == ["alpha.txt", "beta.tex", "empty.dat"]
            assert arc.read("alpha.txt") == a_data
            assert arc.read("beta.tex") == b_data
            assert arc.read("empty.dat") == c_data
            assert arc.entries()[1].type == "image"

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/CLS")
        assert fmt is not None

        # Wrong primary magic
        bad_magic = tmp_path / "bad_magic.dat"
        bad_magic.write_bytes(
            _build_raw_cls(1, 0x20, [(b"a.bin", 0x60, 4)], b"abcd", magic=b"XXXX")
        )
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Wrong sub-magic
        bad_sub = tmp_path / "bad_sub.dat"
        bad_sub.write_bytes(
            _build_raw_cls(1, 0x20, [(b"a.bin", 0x60, 4)], b"abcd", sub_magic=b"NOTLINK!")
        )
        with BinaryReader.open_file(bad_sub) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_sub)

        # Truncated header
        short_hdr = tmp_path / "short.dat"
        short_hdr.write_bytes(b"CLS_FILELINK\x00\x00")
        with BinaryReader.open_file(short_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short_hdr)

        # Insane count
        insane_cnt = tmp_path / "insane.dat"
        insane_cnt.write_bytes(_build_raw_cls(0x50000, 0x20, []))
        with BinaryReader.open_file(insane_cnt) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, insane_cnt)

        # index_offset overlaps header
        idx_in_hdr = tmp_path / "idx_in_hdr.dat"
        idx_in_hdr.write_bytes(_build_raw_cls(1, 0x10, [(b"a.bin", 0x60, 4)], b"1234"))
        with BinaryReader.open_file(idx_in_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, idx_in_hdr)

        # Offset overlaps index table
        overlap = tmp_path / "overlap.dat"
        overlap.write_bytes(_build_raw_cls(1, 0x20, [(b"a.bin", 0x20, 4)], b"1234"))
        with BinaryReader.open_file(overlap) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, overlap)

        # Offset + size extends beyond EOF
        oob = tmp_path / "oob.dat"
        oob.write_bytes(_build_raw_cls(1, 0x20, [(b"a.bin", 0x60, 100)], b"short"))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Empty entry name
        empty_name = tmp_path / "empty_name.dat"
        empty_name.write_bytes(_build_raw_cls(1, 0x20, [(b"\x00", 0x60, 4)], b"1234"))
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # read_entry out-of-bounds
        valid_path = tmp_path / "valid.dat"
        valid_path.write_bytes(_build_cls([("ok.bin", b"1234")]))
        with BinaryReader.open_file(valid_path) as reader:
            _, entries = fmt.list_entries(reader, valid_path)
            bad = dataclasses.replace(entries[0], size=9999)
            with pytest.raises(CorruptArchiveError):
                fmt.read_entry(reader, bad)

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/CLS")
        assert fmt is not None

        out = tmp_path / "invalid.dat"
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [], base_dir=tmp_path)

        too_long = "a" * (NAME_FIELD_SIZE + 1) + ".bin"
        (tmp_path / too_long).write_bytes(b"data")
        with open(out, "wb") as fh:
            with pytest.raises(ValueError):
                fmt.create(fh, [too_long], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        p0 = b"bridge parity payload A"
        p1 = TEXFILE_MAGIC + b"bridge parity payload B" * 4
        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(_build_cls([("first.txt", p0), ("second.tex", p1)]))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "DAT/CLS"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
