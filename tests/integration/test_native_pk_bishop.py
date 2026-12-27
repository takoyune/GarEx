"""Integration, round-trip, and hardening tests for pure-Python PK/BISHOP decoder."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

PK_BISHOP_MAGIC = b"\x8c\x8ePK"
HEADER_SIZE = 0x0C
NAME_FIELD_SIZE = 0x200
ENTRY_SIZE = 0x230


def _build_pk_bishop(
    entries: list[tuple[str, bytes]],
    *,
    header_reserved: int = 0,
    encoding: str = "cp932",
) -> bytes:
    """Build a valid synthetic PK/BISHOP archive."""
    count = len(entries)
    data_start = HEADER_SIZE + count * ENTRY_SIZE

    header = struct.pack("<4siI", PK_BISHOP_MAGIC, count, header_reserved)
    index = bytearray()
    payloads = bytearray()
    cursor = data_start

    for name, data in entries:
        raw_name = name.encode(encoding)
        assert len(raw_name) < NAME_FIELD_SIZE
        index.extend(raw_name.ljust(NAME_FIELD_SIZE, b"\x00"))
        index.extend(b"\x00" * 4)
        index.extend(struct.pack("<II", cursor, len(data)))
        index.extend(b"\x00" * 0x24)
        payloads.extend(data)
        cursor += len(data)

    return bytes(header + index + payloads)


class TestNativePkBishop:
    """Test suite for Bishop PK/BISHOP native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("PK/BISHOP")
        assert fmt is not None
        assert fmt.tag == "PK/BISHOP"
        assert fmt.extensions == ("pk",)
        assert fmt.can_write is True
        assert get_native_format("BISHOP/PK") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("PK/BISHOP")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.pk"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        wrong_magic = tmp_path / "wrong.pk"
        wrong_magic.write_bytes(b"PK\x03\x04" + struct.pack("<iI", 1, 0) + b"\x00" * ENTRY_SIZE)
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 12 bytes)
        tiny_file = tmp_path / "tiny.pk"
        tiny_file.write_bytes(PK_BISHOP_MAGIC + b"\x01\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.pk"
        zero_count.write_bytes(struct.pack("<4siI", PK_BISHOP_MAGIC, 0, 0))
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.pk"
        huge_count.write_bytes(struct.pack("<4siI", PK_BISHOP_MAGIC, 0x40000, 0))
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Index table truncated
        trunc_idx = tmp_path / "trunc_idx.pk"
        trunc_idx.write_bytes(struct.pack("<4siI", PK_BISHOP_MAGIC, 1, 0) + b"\x00" * 16)
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # Entry name empty
        empty_name = tmp_path / "empty_name.pk"
        empty_name.write_bytes(
            struct.pack("<4siI", PK_BISHOP_MAGIC, 1, 0)
            + b"\x00" * NAME_FIELD_SIZE
            + b"\x00" * 4
            + struct.pack("<II", HEADER_SIZE + ENTRY_SIZE, 0)
            + b"\x00" * 0x24
        )
        with BinaryReader.open_file(empty_name) as reader:
            assert not fmt.probe(reader)

        # Entry payload overlaps index
        ovl_probe = tmp_path / "ovl_probe.pk"
        ovl_probe.write_bytes(
            struct.pack("<4siI", PK_BISHOP_MAGIC, 1, 0)
            + b"a.bin".ljust(NAME_FIELD_SIZE, b"\x00")
            + b"\x00" * 4
            + struct.pack("<II", HEADER_SIZE, 4)
            + b"\x00" * 0x24
            + b"data"
        )
        with BinaryReader.open_file(ovl_probe) as reader:
            assert not fmt.probe(reader)

    def test_open_list_read(self, tmp_path: Path) -> None:
        entries_data = [
            ("bg01.png", b"\x89PNG\r\n\x1a\n" + b"bishop-bg"),
            ("voice01.ogg", b"OggS" + b"audio-data" * 3),
            ("script.txt", b"scene 01\n"),
            ("empty.bin", b""),
        ]

        arc_path = tmp_path / "data.pk"
        arc_path.write_bytes(_build_pk_bishop(entries_data, header_reserved=0x1234))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "PK/BISHOP"
            entries = arc.entries()
            assert [e.name for e in entries] == [n for n, _ in entries_data]
            assert [e.size for e in entries] == [len(d) for _, d in entries_data]
            assert entries[0].type == "image"
            assert entries[1].type == "audio"
            assert entries[2].type == "script"
            for name, payload in entries_data:
                assert arc.read(name) == payload

    def test_cp932_entry_names(self, tmp_path: Path) -> None:
        entries_data = [("背景_01.bmp", b"BM\x00\x00\x00\x00")]
        arc_path = tmp_path / "jp.pk"
        arc_path.write_bytes(_build_pk_bishop(entries_data))

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert len(entries) == 1
            assert entries[0].name == "背景_01.bmp"
            assert arc.read("背景_01.bmp") == b"BM\x00\x00\x00\x00"

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "script.txt": b"hello bishop pk\n",
            "title.png": b"\x89PNG\r\n\x1a\n" + b"B" * 64,
            "zero.bin": b"",
        }
        for fname, content in files_map.items():
            (src_dir / fname).write_bytes(content)

        out_arc = tmp_path / "created.pk"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="PK/BISHOP",
        )
        assert res["format"] == "PK/BISHOP"
        assert res["entries_count"] == len(files_map)

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "PK/BISHOP"
            for fname, content in files_map.items():
                assert arc.read(fname) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for fname, content in files_map.items():
            assert (ext_dir / fname).read_bytes() == content

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("PK/BISHOP")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.pk"
        short.write_bytes(PK_BISHOP_MAGIC + b"\x01")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.pk"
        bad_magic.write_bytes(b"XXXX" + b"\x00" * 32)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Negative count
        neg_count = tmp_path / "neg_count.pk"
        neg_count.write_bytes(struct.pack("<4siI", PK_BISHOP_MAGIC, -1, 0))
        with BinaryReader.open_file(neg_count) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_count)

        # Directory table extends past EOF
        trunc_dir = tmp_path / "trunc_dir.pk"
        trunc_dir.write_bytes(struct.pack("<4siI", PK_BISHOP_MAGIC, 2, 0) + b"\x00" * ENTRY_SIZE)
        with BinaryReader.open_file(trunc_dir) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_dir)

        # Empty entry name
        empty_name = tmp_path / "empty_name.pk"
        empty_name.write_bytes(
            struct.pack("<4siI", PK_BISHOP_MAGIC, 1, 0)
            + b"\x00" * NAME_FIELD_SIZE
            + b"\x00" * 4
            + struct.pack("<II", HEADER_SIZE + ENTRY_SIZE, 4)
            + b"\x00" * 0x24
            + b"data"
        )
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # Entry payload extends past EOF
        oob = tmp_path / "oob.pk"
        oob.write_bytes(
            struct.pack("<4siI", PK_BISHOP_MAGIC, 1, 0)
            + b"a.bin".ljust(NAME_FIELD_SIZE, b"\x00")
            + b"\x00" * 4
            + struct.pack("<II", HEADER_SIZE + ENTRY_SIZE, 999)
            + b"\x00" * 0x24
            + b"tiny"
        )
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Entry payload overlaps header/index
        ovl = tmp_path / "ovl.pk"
        ovl.write_bytes(
            struct.pack("<4siI", PK_BISHOP_MAGIC, 1, 0)
            + b"a.bin".ljust(NAME_FIELD_SIZE, b"\x00")
            + b"\x00" * 4
            + struct.pack("<II", HEADER_SIZE, 4)
            + b"\x00" * 0x24
            + b"data"
        )
        with BinaryReader.open_file(ovl) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl)

    def test_create_validation_errors(self, tmp_path: Path) -> None:
        fmt = get_native_format("PK/BISHOP")
        assert fmt is not None
        out = tmp_path / "out.pk"

        with pytest.raises(ValueError, match="entry count"):
            with out.open("wb") as fh:
                fmt.create(fh, [], base_dir=tmp_path)

        long_name = "a" * NAME_FIELD_SIZE
        with pytest.raises(ValueError, match="exceeds"):
            with out.open("wb") as fh:
                fmt.create(fh, [long_name], base_dir=tmp_path)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity payload alpha"),
            ("beta.bin", b"\x00\x01\x02\x03" * 16),
        ]
        arc_path = tmp_path / "parity.pk"
        arc_path.write_bytes(_build_pk_bishop(entries_data))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "PK/BISHOP"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
