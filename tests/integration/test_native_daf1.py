"""Integration, round-trip, and hardening tests for pure-Python DenSDK DAF1/DAF2 decoder."""

from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

DAF1_MAGIC = b"DAF1"
DAF2_MAGIC = b"DAF2"
DAF1_HEADER_SIZE = 0x14
DAF2_HEADER_SIZE = 0x30


def _build_daf1(
    entries: list[tuple[str, bytes, bool]],
    *,
    encoding: str = "cp932",
    null_terminate_names: bool = True,
) -> bytes:
    """Build a synthetic DAF1 archive.

    Each item in ``entries`` is ``(name, raw_payload, compress)``.
    """
    prepared: list[tuple[bytes, bytes, int, int]] = []
    for name, raw, compress in entries:
        raw_name = name.encode(encoding)
        if null_terminate_names:
            raw_name = raw_name + b"\x00"
        if compress:
            stored = zlib.compress(raw)
            is_packed = 1
        else:
            stored = raw
            is_packed = 0
        prepared.append((raw_name, stored, len(raw), is_packed))

    index_size = sum(0x18 + len(raw_name) for raw_name, _, _, _ in prepared)
    data_offset = DAF1_HEADER_SIZE + index_size

    index = bytearray()
    payloads = bytearray()
    cursor = data_offset
    for raw_name, stored, unpacked_size, is_packed in prepared:
        entry_size = 0x18 + len(raw_name)
        index.extend(
            struct.pack(
                "<IIIIII",
                entry_size,
                cursor,
                len(stored),
                unpacked_size,
                0,
                is_packed,
            )
        )
        index.extend(raw_name)
        payloads.extend(stored)
        cursor += len(stored)

    header = struct.pack(
        "<4sIiII",
        DAF1_MAGIC,
        DAF1_HEADER_SIZE,
        len(entries),
        0,
        data_offset,
    )
    return bytes(header + index + payloads)


def _build_daf2(
    entries: list[tuple[str, bytes, bool]],
    *,
    key: int = 0x12345678,
    compress_index: bool = True,
    encoding: str = "cp932",
) -> bytes:
    """Build a synthetic DAF2 archive with XOR-obfuscated header/index."""
    prepared: list[tuple[bytes, bytes, int, int]] = []
    for name, raw, compress in entries:
        raw_name = name.encode(encoding) + b"\x00"
        if compress:
            stored = zlib.compress(raw)
            is_packed = 1
        else:
            stored = raw
            is_packed = 0
        prepared.append((raw_name, stored, len(raw), is_packed))

    index_buf = bytearray()
    payloads = bytearray()
    rel_cursor = 0
    for raw_name, stored, unpacked_size, is_packed in prepared:
        entry_size = 0x34 + len(raw_name)
        rec = bytearray(entry_size)
        struct.pack_into(
            "<IIII",
            rec,
            0x00,
            (entry_size ^ key) & 0xFFFFFFFF,
            (rel_cursor ^ key) & 0xFFFFFFFF,
            (len(stored) ^ key) & 0xFFFFFFFF,
            (unpacked_size ^ key) & 0xFFFFFFFF,
        )
        struct.pack_into("<I", rec, 0x30, is_packed)
        rec[0x34:] = raw_name
        index_buf.extend(rec)
        payloads.extend(stored)
        rel_cursor += len(stored)

    unpacked_index_size = len(index_buf)
    if compress_index:
        stored_index = zlib.compress(bytes(index_buf))
        index_packed_flag = 1
    else:
        stored_index = bytes(index_buf)
        index_packed_flag = 0

    packed_index_size = len(stored_index)
    base_offset = DAF2_HEADER_SIZE + packed_index_size

    header = bytearray(DAF2_HEADER_SIZE)
    header[0x00:0x04] = DAF2_MAGIC
    struct.pack_into(
        "<IIIIIiI",
        header,
        0x04,
        0,
        (len(entries) ^ key) & 0xFFFFFFFF,
        0,
        (packed_index_size ^ key) & 0xFFFFFFFF,
        (unpacked_index_size ^ key) & 0xFFFFFFFF,
        index_packed_flag,
        (base_offset ^ key) & 0xFFFFFFFF,
    )
    # Key bytes embedded at 0x20, 0x25, 0x2A, 0x2F (MSB -> LSB)
    header[0x20] = (key >> 24) & 0xFF
    header[0x25] = (key >> 16) & 0xFF
    header[0x2A] = (key >> 8) & 0xFF
    header[0x2F] = key & 0xFF

    return bytes(header) + stored_index + bytes(payloads)


class TestNativeDaf1:
    """Test suite for DenSDK engine DAF1/DAF2 (.dat) native format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("DAF1")
        assert fmt is not None
        assert fmt.tag == "DAF1"
        assert fmt.extensions == ("dat",)
        assert fmt.can_write is True
        assert get_native_format("DENSDK/DAF") is fmt
        assert get_native_format("DAF") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAF1")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.dat"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Truncated header
        tiny = tmp_path / "tiny.dat"
        tiny.write_bytes(b"DAF1\x14\x00\x00\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert not fmt.probe(reader)

        # Wrong magic
        wrong = tmp_path / "wrong.dat"
        wrong.write_bytes(b"NOPE" + b"\x00" * 64)
        with BinaryReader.open_file(wrong) as reader:
            assert not fmt.probe(reader)

        # DAF1 with zero count
        zero_cnt = tmp_path / "zero.dat"
        zero_cnt.write_bytes(struct.pack("<4sIiII", DAF1_MAGIC, 0x14, 0, 0, 0x20) + b"\x00" * 32)
        with BinaryReader.open_file(zero_cnt) as reader:
            assert not fmt.probe(reader)

        # DAF1 with invalid data_offset <= index_offset
        bad_off = tmp_path / "bad_off.dat"
        bad_off.write_bytes(struct.pack("<4sIiII", DAF1_MAGIC, 0x14, 1, 0, 0x14) + b"\x00" * 32)
        with BinaryReader.open_file(bad_off) as reader:
            assert not fmt.probe(reader)

        # Valid DAF1 passes probe
        valid_daf1 = tmp_path / "valid1.dat"
        valid_daf1.write_bytes(_build_daf1([("a.txt", b"hello", False)]))
        with BinaryReader.open_file(valid_daf1) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_daf1)
        assert probe_info is not None
        assert probe_info["format"] == "DAF1"

        # Valid DAF2 passes probe
        valid_daf2 = tmp_path / "valid2.dat"
        valid_daf2.write_bytes(_build_daf2([("b.txt", b"world", True)]))
        with BinaryReader.open_file(valid_daf2) as reader:
            assert fmt.probe(reader)

    def test_daf1_open_list_read_raw_and_zlib(self, tmp_path: Path) -> None:
        raw_payload = b"DenSDK raw entry payload\n" * 4
        packed_payload = b"DenSDK zlib compressed payload!\n" * 30
        empty_payload = b""

        arc_path = tmp_path / "sample1.dat"
        arc_path.write_bytes(
            _build_daf1(
                [
                    ("scripts\\main.txt", raw_payload, False),
                    ("cg/title.png", packed_payload, True),
                    ("empty.bin", empty_payload, False),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAF1"
            entries = arc.entries()
            assert [e.name for e in entries] == ["scripts/main.txt", "cg/title.png", "empty.bin"]
            assert entries[0].size == len(raw_payload)
            assert entries[0].packed_size is None
            assert entries[1].size == len(packed_payload)
            assert entries[1].packed_size is not None
            assert entries[1].packed_size < len(packed_payload)
            assert entries[2].size == 0

            assert arc.read("scripts/main.txt") == raw_payload
            assert arc.read("cg/title.png") == packed_payload
            assert arc.read("empty.bin") == empty_payload

    def test_daf1_non_null_terminated_name(self, tmp_path: Path) -> None:
        payload = b"fixed name payload"
        arc_path = tmp_path / "nonull.dat"
        arc_path.write_bytes(_build_daf1([("voice/v01.ogg", payload, False)], null_terminate_names=False))

        with garex.open_archive(arc_path, backend="native") as arc:
            assert [e.name for e in arc.entries()] == ["voice/v01.ogg"]
            assert arc.read("voice/v01.ogg") == payload

    def test_daf2_compressed_and_uncompressed_index(self, tmp_path: Path) -> None:
        raw_payload = b"DAF2 raw data block"
        packed_payload = b"DAF2 compressed resource data!\n" * 25

        for compress_idx, key in ((True, 0xA5C3F019), (False, 0x0F1E2D3C)):
            arc_path = tmp_path / f"sample2_{int(compress_idx)}.dat"
            arc_path.write_bytes(
                _build_daf2(
                    [
                        ("画像\\背景.bmp", raw_payload, False),
                        ("script/scene01.txt", packed_payload, True),
                    ],
                    key=key,
                    compress_index=compress_idx,
                )
            )

            with garex.open_archive(arc_path, backend="native") as arc:
                assert arc.format == "DAF2"
                entries = arc.entries()
                assert [e.name for e in entries] == ["画像/背景.bmp", "script/scene01.txt"]
                assert arc.read("画像/背景.bmp") == raw_payload
                assert arc.read("script/scene01.txt") == packed_payload

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "readme.txt": b"hello densdk daf1\n",
            "sub/data.bin": b"\x00\x01\x02\x03" * 32,
            "zero.dat": b"",
        }
        for rel, content in files_map.items():
            full = src_dir / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(content)

        out_arc = tmp_path / "created.dat"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="DAF1",
        )
        assert res["format"] == "DAF1"
        assert res["entries_count"] == len(files_map)

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "DAF1"
            for rel, content in files_map.items():
                assert arc.read(rel) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel, content in files_map.items():
            assert (ext_dir / rel).read_bytes() == content

    def test_corrupt_bounds_and_zlib_errors_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAF1")
        assert fmt is not None

        # Truncated DAF1 header
        short1 = tmp_path / "short1.dat"
        short1.write_bytes(b"DAF1\x00\x00")
        with BinaryReader.open_file(short1) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short1)

        # DAF1 entry_size <= 0x18
        bad_es = tmp_path / "bad_es.dat"
        bad_es.write_bytes(
            struct.pack("<4sIiII", DAF1_MAGIC, 0x14, 1, 0, 0x2C)
            + struct.pack("<IIIIII", 0x18, 0x2C, 4, 4, 0, 0)
            + b"data"
        )
        with BinaryReader.open_file(bad_es) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_es)

        # DAF1 entry extends past EOF
        oob1 = tmp_path / "oob1.dat"
        oob1.write_bytes(
            struct.pack("<4sIiII", DAF1_MAGIC, 0x14, 1, 0, 0x32)
            + struct.pack("<IIIIII", 0x1E, 0x32, 999, 999, 0, 0)
            + b"a.bin\x00"
            + b"tiny"
        )
        with BinaryReader.open_file(oob1) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob1)

        # DAF1 entry overlaps index table
        ovl1 = tmp_path / "ovl1.dat"
        ovl1.write_bytes(
            struct.pack("<4sIiII", DAF1_MAGIC, 0x14, 1, 0, 0x32)
            + struct.pack("<IIIIII", 0x1E, 0x14, 4, 4, 0, 0)
            + b"a.bin\x00"
            + b"data"
        )
        with BinaryReader.open_file(ovl1) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl1)

        # DAF1 corrupt zlib stream
        raw_name = b"bad.bin\x00"
        bad_zlib = b"\x78\x9c\xff\xff\xff\xff"
        data_offset = DAF1_HEADER_SIZE + 0x18 + len(raw_name)
        bad_z_path = tmp_path / "bad_zlib.dat"
        bad_z_path.write_bytes(
            struct.pack("<4sIiII", DAF1_MAGIC, DAF1_HEADER_SIZE, 1, 0, data_offset)
            + struct.pack("<IIIIII", 0x18 + len(raw_name), data_offset, len(bad_zlib), 32, 0, 1)
            + raw_name
            + bad_zlib
        )
        with garex.open_archive(bad_z_path, backend="native") as arc:
            with pytest.raises(CorruptArchiveError):
                arc.read("bad.bin")

        # DAF2 truncated header
        short2 = tmp_path / "short2.dat"
        short2.write_bytes(b"DAF2" + b"\x00" * 16)
        with BinaryReader.open_file(short2) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short2)

        # DAF2 corrupt compressed index
        key = 0x11223344
        hdr = bytearray(DAF2_HEADER_SIZE)
        hdr[0x00:0x04] = DAF2_MAGIC
        struct.pack_into(
            "<IIIIIiI",
            hdr,
            0x04,
            0,
            (1 ^ key) & 0xFFFFFFFF,
            0,
            (6 ^ key) & 0xFFFFFFFF,
            (64 ^ key) & 0xFFFFFFFF,
            1,
            (0x36 ^ key) & 0xFFFFFFFF,
        )
        hdr[0x20] = (key >> 24) & 0xFF
        hdr[0x25] = (key >> 16) & 0xFF
        hdr[0x2A] = (key >> 8) & 0xFF
        hdr[0x2F] = key & 0xFF
        bad_idx2 = tmp_path / "bad_idx2.dat"
        bad_idx2.write_bytes(bytes(hdr) + b"\x78\x9c\xff\xff\xff\xff")
        with BinaryReader.open_file(bad_idx2) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_idx2)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        for name, data in (
            ("parity1.dat", _build_daf1([("alpha.txt", b"daf1 alpha", False), ("beta.txt", b"daf1 beta " * 10, True)])),
            ("parity2.dat", _build_daf2([("gamma.txt", b"daf2 gamma", False), ("delta.txt", b"daf2 delta " * 10, True)])),
        ):
            arc_path = tmp_path / name
            arc_path.write_bytes(data)

            with garex.open_archive(arc_path, backend="native") as native_arc:
                native_entries = native_arc.entries()
                native_data = {e.name: native_arc.read(e.name) for e in native_entries}

            with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
                bridge_entries = bridge_arc.entries()
                assert len(bridge_entries) == len(native_entries)
                for ne, be in zip(native_entries, bridge_entries, strict=True):
                    assert be.name == ne.name
                    assert bridge_arc.read(be.name) == native_data[ne.name]
