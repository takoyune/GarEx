"""Integration, round-trip, and hardening tests for pure-Python GLNK/MIRIS decoder."""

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

GLNK_MAGIC = b"GLNK"
HEADER_SIZE = 0x12


def _build_glnk(
    entries: list[tuple[str, bytes]],
    *,
    version: int = 0x6E,
    trailing_index: bool = False,
    extra_u32: int = 0,
    encoding: str = "cp932",
) -> bytes:
    """Build a valid synthetic GLNK/MIRIS archive."""
    entry_tail_size = 12 if version >= 0x6E else 8
    encoded = [(name.encode(encoding), data) for name, data in entries]

    index_length = sum(1 + len(raw_name) + entry_tail_size for raw_name, _ in encoded)
    if trailing_index:
        data_start = HEADER_SIZE
        index_offset = data_start + sum(len(data) for _, data in encoded)
    else:
        index_offset = HEADER_SIZE
        data_start = index_offset + index_length

    index = bytearray()
    payloads = bytearray()
    cursor = data_start
    for raw_name, data in encoded:
        index.append(len(raw_name))
        index.extend(raw_name)
        if version >= 0x6E:
            index.extend(struct.pack("<III", cursor, len(data), extra_u32))
        else:
            index.extend(struct.pack("<II", cursor, len(data)))
        payloads.extend(data)
        cursor += len(data)

    header = struct.pack("<4sHiIi", GLNK_MAGIC, version, len(entries), index_offset, index_length)
    if trailing_index:
        return bytes(header + payloads + index)
    return bytes(header + index + payloads)


class TestNativeGlnkMiris:
    """Test suite for Studio Miris GLNK/MIRIS native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("GLNK/MIRIS")
        assert fmt is not None
        assert fmt.tag == "GLNK/MIRIS"
        assert fmt.extensions == ("dat", "glk", "mlk", "slk", "gl", "ml", "sl", "ets", "etg", "etm")
        assert fmt.can_write is True
        assert get_native_format("GLNK") is fmt
        assert get_native_format("ETERNITY/GLNK") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("GLNK/MIRIS")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.glk"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        wrong_magic = tmp_path / "wrong.glk"
        wrong_magic.write_bytes(b"NOPE" + struct.pack("<HiIi", 0x6E, 1, HEADER_SIZE, 20) + b"\x00" * 32)
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 18 bytes)
        tiny_file = tmp_path / "tiny.glk"
        tiny_file.write_bytes(b"GLNK\x6e\x00\x01\x00\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.glk"
        zero_count.write_bytes(struct.pack("<4sHiIi", GLNK_MAGIC, 0x6E, 0, HEADER_SIZE, 16) + b"\x00" * 16)
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.glk"
        huge_count.write_bytes(struct.pack("<4sHiIi", GLNK_MAGIC, 0x6E, 0x40000, HEADER_SIZE, 16) + b"\x00" * 16)
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Index extends past EOF
        bad_idx = tmp_path / "bad_idx.glk"
        bad_idx.write_bytes(struct.pack("<4sHiIi", GLNK_MAGIC, 0x6E, 1, HEADER_SIZE, 100) + b"\x00" * 20)
        with BinaryReader.open_file(bad_idx) as reader:
            assert not fmt.probe(reader)

        # First entry name length overflows index length
        bad_name = tmp_path / "bad_name.glk"
        bad_name.write_bytes(struct.pack("<4sHiIi", GLNK_MAGIC, 0x6E, 1, HEADER_SIZE, 14) + b"\x20" + b"a" * 13)
        with BinaryReader.open_file(bad_name) as reader:
            assert not fmt.probe(reader)

    def test_open_list_read_v6e_and_legacy(self, tmp_path: Path) -> None:
        entries_data = [
            ("bg01.png", b"\x89PNG\r\n\x1a\n" + b"image-data"),
            ("voice01.ogg", b"OggS" + b"audio-data" * 3),
            ("empty.txt", b""),
        ]

        # Version 0x6E (12-byte entry tail), leading index
        v6e_path = tmp_path / "v6e.glk"
        v6e_path.write_bytes(_build_glnk(entries_data, version=0x6E, trailing_index=False, extra_u32=0x12345678))
        with garex.open_archive(v6e_path, backend="native") as arc:
            assert arc.format == "GLNK/MIRIS"
            entries = arc.entries()
            assert [e.name for e in entries] == ["bg01.png", "voice01.ogg", "empty.txt"]
            assert [e.size for e in entries] == [len(d) for _, d in entries_data]
            assert entries[0].type == "image"
            assert entries[1].type == "audio"
            assert entries[2].type == "script"
            for name, payload in entries_data:
                assert arc.read(name) == payload

        # Legacy version < 0x6E (8-byte entry tail), trailing index
        legacy_path = tmp_path / "legacy.mlk"
        legacy_path.write_bytes(_build_glnk(entries_data, version=0x60, trailing_index=True))
        with garex.open_archive(legacy_path, backend="native") as arc:
            assert arc.format == "GLNK/MIRIS"
            entries = arc.entries()
            assert [e.name for e in entries] == ["bg01.png", "voice01.ogg", "empty.txt"]
            for name, payload in entries_data:
                assert arc.read(name) == payload

    def test_cp932_entry_names(self, tmp_path: Path) -> None:
        entries_data = [("背景_01.bmp", b"BM\x00\x00\x00\x00")]
        arc_path = tmp_path / "jp.dat"
        arc_path.write_bytes(_build_glnk(entries_data, version=0x6E))

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert len(entries) == 1
            assert entries[0].name == "背景_01.bmp"
            assert arc.read("背景_01.bmp") == b"BM\x00\x00\x00\x00"

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "script.txt": b"hello studio miris\n",
            "title.png": b"\x89PNG\r\n\x1a\n" + b"X" * 64,
            "zero.bin": b"",
        }
        for fname, content in files_map.items():
            (src_dir / fname).write_bytes(content)

        out_arc = tmp_path / "created.glk"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="GLNK/MIRIS",
        )
        assert res["format"] == "GLNK/MIRIS"
        assert res["entries_count"] == len(files_map)

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "GLNK/MIRIS"
            for fname, content in files_map.items():
                assert arc.read(fname) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for fname, content in files_map.items():
            assert (ext_dir / fname).read_bytes() == content

    def test_corrupt_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("GLNK/MIRIS")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.glk"
        short.write_bytes(b"GLNK\x6e\x00")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.glk"
        bad_magic.write_bytes(b"XXXX" + b"\x00" * 32)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Index offset overlaps header
        idx_hdr = tmp_path / "idx_hdr.glk"
        idx_hdr.write_bytes(struct.pack("<4sHiIi", GLNK_MAGIC, 0x6E, 1, 8, 16) + b"\x00" * 32)
        with BinaryReader.open_file(idx_hdr) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, idx_hdr)

        # Index length negative
        neg_idx = tmp_path / "neg_idx.glk"
        neg_idx.write_bytes(struct.pack("<4sHiIi", GLNK_MAGIC, 0x6E, 1, HEADER_SIZE, -4) + b"\x00" * 32)
        with BinaryReader.open_file(neg_idx) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg_idx)

        # Entry payload extends past EOF
        oob_index = bytes([len(b"a.bin")]) + b"a.bin" + struct.pack("<III", HEADER_SIZE + 18, 999, 0)
        oob_hdr = struct.pack("<4sHiIi", GLNK_MAGIC, 0x6E, 1, HEADER_SIZE, len(oob_index))
        oob = tmp_path / "oob.glk"
        oob.write_bytes(oob_hdr + oob_index + b"tiny")
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Entry payload overlaps index table
        ovl_index = bytes([len(b"a.bin")]) + b"a.bin" + struct.pack("<III", HEADER_SIZE, 4, 0)
        ovl_hdr = struct.pack("<4sHiIi", GLNK_MAGIC, 0x6E, 1, HEADER_SIZE, len(ovl_index))
        ovl = tmp_path / "ovl.glk"
        ovl.write_bytes(ovl_hdr + ovl_index + b"data")
        with BinaryReader.open_file(ovl) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl)

        # Index truncated before finishing all entries
        trunc_index = bytes([len(b"a.bin")]) + b"a.bin" + struct.pack("<III", HEADER_SIZE + 18, 4, 0)
        trunc_hdr = struct.pack("<4sHiIi", GLNK_MAGIC, 0x6E, 2, HEADER_SIZE, len(trunc_index))
        trunc = tmp_path / "trunc.glk"
        trunc.write_bytes(trunc_hdr + trunc_index + b"data")
        with BinaryReader.open_file(trunc) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity payload alpha"),
            ("beta.bin", b"\x00\x01\x02\x03" * 16),
        ]
        arc_path = tmp_path / "parity.glk"
        arc_path.write_bytes(_build_glnk(entries_data, version=0x6E))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "GLNK/MIRIS"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
