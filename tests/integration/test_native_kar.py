"""Integration, round-trip, and hardening tests for pure-Python Cadath KAR decoder."""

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

KAR_MAGIC = b"KAR\x00"
HEADER_SIZE = 0x0C
ENTRY_SIZE = 0x28
NAME_FIELD_SIZE = 0x20


def _xor_bytes(data: bytes, key: int) -> bytes:
    key &= 0xFF
    if key == 0 or not data:
        return data
    return data.translate(bytes(i ^ key for i in range(256)))


def _build_kar(
    entries: list[tuple[str, bytes]],
    *,
    reserved: int = 0,
    encoding: str = "cp932",
    encrypt: bool = True,
) -> bytes:
    """Build a synthetic Cadath KAR archive."""
    count = len(entries)
    index_end = HEADER_SIZE + count * ENTRY_SIZE

    index = bytearray()
    payloads = bytearray()
    cursor = index_end

    for name, raw_data in entries:
        encoded_name = name.encode(encoding)
        assert len(encoded_name) <= NAME_FIELD_SIZE
        name_field = encoded_name.ljust(NAME_FIELD_SIZE, b"\x00")

        stored = raw_data
        if encrypt:
            ext = Path(name).suffix.lower()
            if ext == ".ns6":
                stored = _xor_bytes(raw_data, (len(raw_data) // 7) & 0xFF)
            elif ext == ".ns5":
                stored = _xor_bytes(raw_data, (len(raw_data) // 13) & 0xFF)

        index.extend(name_field)
        index.extend(struct.pack("<II", len(stored), cursor))
        payloads.extend(stored)
        cursor += len(stored)

    header = struct.pack("<4siI", KAR_MAGIC, count, reserved)
    return bytes(header + index + payloads)


class TestNativeKar:
    """Test suite for Cadath KAR (.bin) native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("KAR")
        assert fmt is not None
        assert fmt.tag == "KAR"
        assert fmt.extensions == ("bin",)
        assert fmt.can_write is True
        assert get_native_format("CADATH/KAR") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("KAR")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.bin"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        wrong_magic = tmp_path / "wrong.bin"
        wrong_magic.write_bytes(
            b"NOPE"
            + struct.pack("<iI", 1, 0)
            + b"a.txt".ljust(NAME_FIELD_SIZE, b"\x00")
            + struct.pack("<II", 4, HEADER_SIZE + ENTRY_SIZE)
            + b"data"
        )
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 12 bytes)
        tiny_file = tmp_path / "tiny.bin"
        tiny_file.write_bytes(b"KAR\x00\x01\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.bin"
        zero_count.write_bytes(struct.pack("<4siI", KAR_MAGIC, 0, 0) + b"\x00" * 64)
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.bin"
        huge_count.write_bytes(struct.pack("<4siI", KAR_MAGIC, 0x40000, 0) + b"\x00" * 64)
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Index table truncated
        trunc_idx = tmp_path / "trunc_idx.bin"
        trunc_idx.write_bytes(struct.pack("<4siI", KAR_MAGIC, 2, 0) + b"a.txt".ljust(NAME_FIELD_SIZE, b"\x00"))
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # Entry offset out of bounds in probe
        oob_entry = tmp_path / "oob_probe.bin"
        oob_entry.write_bytes(
            struct.pack("<4siI", KAR_MAGIC, 1, 0)
            + b"a.txt".ljust(NAME_FIELD_SIZE, b"\x00")
            + struct.pack("<II", 10, 999)
        )
        with BinaryReader.open_file(oob_entry) as reader:
            assert not fmt.probe(reader)

        # Valid archive passes probe
        valid_file = tmp_path / "valid.bin"
        valid_file.write_bytes(_build_kar([("test.txt", b"hello")]))
        with BinaryReader.open_file(valid_file) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_file)
        assert probe_info is not None
        assert probe_info["format"] == "KAR"

    def test_open_list_read_raw_and_xor_scripts(self, tmp_path: Path) -> None:
        raw_data = b"plain cadath resource payload\n" * 3
        ns6_plain = b"NS6 script content line 1\nNS6 script content line 2\n" * 2
        ns5_plain = b"NS5 script content alpha\nNS5 script content beta\n" * 3
        empty_data = b""

        arc_path = tmp_path / "mixed.bin"
        arc_path.write_bytes(
            _build_kar(
                [
                    ("readme.txt", raw_data),
                    ("scene01.ns6", ns6_plain),
                    ("SCRIPT02.NS5", ns5_plain),
                    ("empty.dat", empty_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "KAR"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "readme.txt",
                "scene01.ns6",
                "SCRIPT02.NS5",
                "empty.dat",
            ]
            assert entries[0].size == len(raw_data)
            assert entries[1].size == len(ns6_plain)
            assert entries[2].size == len(ns5_plain)
            assert entries[3].size == 0

            assert arc.read("readme.txt") == raw_data
            assert arc.read("scene01.ns6") == ns6_plain
            assert arc.read("SCRIPT02.NS5") == ns5_plain
            assert arc.read("empty.dat") == empty_data

    def test_cp932_entry_names(self, tmp_path: Path) -> None:
        payload = b"japanese filename payload"
        arc_path = tmp_path / "jp.bin"
        arc_path.write_bytes(_build_kar([("背景_01.bmp", payload)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert len(entries) == 1
            assert entries[0].name == "背景_01.bmp"
            assert arc.read("背景_01.bmp") == payload

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "readme.txt": b"hello cadath kar\n",
            "intro.ns6": b"ns6 script body " * 10,
            "voice.ns5": b"ns5 script body " * 11,
            "zero.dat": b"",
        }
        for rel, content in files_map.items():
            (src_dir / rel).write_bytes(content)

        out_arc = tmp_path / "created.bin"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="KAR",
        )
        assert res["format"] == "KAR"
        assert res["entries_count"] == len(files_map)

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "KAR"
            for rel, content in files_map.items():
                assert arc.read(rel) == content

        # Verify on-disk XOR encryption was actually applied for .ns6 / .ns5
        raw_arc = out_arc.read_bytes()
        assert files_map["intro.ns6"] not in raw_arc
        assert files_map["voice.ns5"] not in raw_arc
        assert files_map["readme.txt"] in raw_arc

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel, content in files_map.items():
            assert (ext_dir / rel).read_bytes() == content

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("KAR")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.bin"
        short.write_bytes(b"KAR\x00\x01")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.bin"
        bad_magic.write_bytes(b"XXXX" + struct.pack("<iI", 1, 0) + b"\x00" * ENTRY_SIZE)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Empty filename
        empty_name = tmp_path / "empty_name.bin"
        empty_name.write_bytes(
            struct.pack("<4siI", KAR_MAGIC, 1, 0)
            + b"\x00" * NAME_FIELD_SIZE
            + struct.pack("<II", 4, HEADER_SIZE + ENTRY_SIZE)
            + b"data"
        )
        with BinaryReader.open_file(empty_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty_name)

        # Entry payload extends past EOF
        oob = tmp_path / "oob.bin"
        oob.write_bytes(
            struct.pack("<4siI", KAR_MAGIC, 1, 0)
            + b"a.bin".ljust(NAME_FIELD_SIZE, b"\x00")
            + struct.pack("<II", 999, HEADER_SIZE + ENTRY_SIZE)
            + b"tiny"
        )
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Entry payload overlaps directory index
        ovl = tmp_path / "ovl.bin"
        ovl.write_bytes(
            struct.pack("<4siI", KAR_MAGIC, 1, 0)
            + b"a.bin".ljust(NAME_FIELD_SIZE, b"\x00")
            + struct.pack("<II", 4, HEADER_SIZE)
            + b"data"
        )
        with BinaryReader.open_file(ovl) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl)

        # Entry name too long on create
        src_dir = tmp_path / "long_src"
        src_dir.mkdir()
        long_name = "a" * (NAME_FIELD_SIZE + 1) + ".bin"
        (src_dir / long_name).write_bytes(b"x")
        with pytest.raises(ValueError):
            NativeBackend().create_archive(
                tmp_path / "long_out.bin",
                [long_name],
                base_dir=src_dir,
                format="KAR",
            )

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity payload alpha"),
            ("script.ns6", b"bridge parity ns6 script payload " * 4),
            ("script.ns5", b"bridge parity ns5 script payload " * 5),
        ]
        arc_path = tmp_path / "parity.bin"
        arc_path.write_bytes(_build_kar(entries_data))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "KAR"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
