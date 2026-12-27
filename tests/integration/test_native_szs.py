"""Integration, round-trip, and hardening tests for pure-Python SLG SZS decoder."""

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

SZS_MAGIC = b"SZS1"
SZS_VERSION_MARKER = b"00__"
HEADER_SIZE = 0x10
ENTRY_NAME_SIZE = 0x100
ENTRY_META_SIZE = 0x10
ENTRY_RECORD_SIZE = ENTRY_NAME_SIZE + ENTRY_META_SIZE
XOR_KEY = 0x90
_XOR_TABLE = bytes(i ^ XOR_KEY for i in range(256))


def _xor_bytes(data: bytes) -> bytes:
    """XOR data with the SZS key (0x90)."""
    return data.translate(_XOR_TABLE)


def _build_szs(
    entries: list[tuple[str, bytes]],
    *,
    version_byte: bytes = b"0",
    encoding: str = "cp932",
    xor_payload: bool = True,
) -> bytes:
    """Build a synthetic SLG SZS archive."""
    count = len(entries)
    data_start = HEADER_SIZE + count * ENTRY_RECORD_SIZE

    index = bytearray()
    payloads = bytearray()
    cursor = data_start
    for name, raw_payload in entries:
        stored_name = name.replace("/", ";").encode(encoding)
        assert len(stored_name) <= ENTRY_NAME_SIZE
        name_field = stored_name.ljust(ENTRY_NAME_SIZE, b"\x00")
        stored_payload = _xor_bytes(raw_payload) if xor_payload else raw_payload
        index.extend(name_field)
        index.extend(struct.pack("<qII", cursor, len(stored_payload), 0))
        payloads.extend(stored_payload)
        cursor += len(stored_payload)

    header = SZS_MAGIC + version_byte + b"0__" + struct.pack("<Ii", 0, count)
    return bytes(header + index + payloads)


class TestNativeSzs:
    """Test suite for SLG system SZS native archive format."""

    def test_registry_and_aliases(self) -> None:
        fmt = get_native_format("SZS")
        assert fmt is not None
        assert fmt.tag == "SZS"
        assert fmt.extensions == ("szs",)
        assert fmt.can_write is True
        assert get_native_format("SZS1") is fmt
        assert get_native_format("SLG/SZS") is fmt

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("SZS")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.szs"
        rand_file.write_bytes(os.urandom(512))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        wrong_magic = tmp_path / "wrong.szs"
        wrong_magic.write_bytes(b"NOPE00__\x00\x00\x00\x00" + struct.pack("<i", 1) + b"\x00" * ENTRY_RECORD_SIZE)
        with BinaryReader.open_file(wrong_magic) as reader:
            assert not fmt.probe(reader)

        # Bad version byte (non-digit)
        bad_ver = tmp_path / "bad_ver.szs"
        bad_ver.write_bytes(_build_szs([("a.txt", b"hi")], version_byte=b"X"))
        with BinaryReader.open_file(bad_ver) as reader:
            assert not fmt.probe(reader)

        # Bad version suffix (not "0__")
        bad_suffix = tmp_path / "bad_suffix.szs"
        data = bytearray(_build_szs([("a.txt", b"hi")]))
        data[5:8] = b"1__"
        bad_suffix.write_bytes(bytes(data))
        with BinaryReader.open_file(bad_suffix) as reader:
            assert not fmt.probe(reader)

        # Truncated header (< 16 bytes)
        tiny_file = tmp_path / "tiny.szs"
        tiny_file.write_bytes(b"SZS100__\x00\x00")
        with BinaryReader.open_file(tiny_file) as reader:
            assert not fmt.probe(reader)

        # Zero count
        zero_count = tmp_path / "zero.szs"
        zero_count.write_bytes(SZS_MAGIC + SZS_VERSION_MARKER + struct.pack("<Ii", 0, 0) + b"\x00" * 32)
        with BinaryReader.open_file(zero_count) as reader:
            assert not fmt.probe(reader)

        # Insane count (>= 0x40000)
        huge_count = tmp_path / "huge.szs"
        huge_count.write_bytes(SZS_MAGIC + SZS_VERSION_MARKER + struct.pack("<Ii", 0, 0x40000) + b"\x00" * 32)
        with BinaryReader.open_file(huge_count) as reader:
            assert not fmt.probe(reader)

        # Index truncated
        trunc_idx = tmp_path / "trunc_idx.szs"
        trunc_idx.write_bytes(SZS_MAGIC + SZS_VERSION_MARKER + struct.pack("<Ii", 0, 2) + b"\x00" * ENTRY_RECORD_SIZE)
        with BinaryReader.open_file(trunc_idx) as reader:
            assert not fmt.probe(reader)

        # Valid archive passes probe
        valid_file = tmp_path / "valid.szs"
        valid_file.write_bytes(_build_szs([("test.txt", b"hello")]))
        with BinaryReader.open_file(valid_file) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid_file)
        assert probe_info is not None
        assert probe_info["format"] == "SZS"

    def test_open_list_read_xor_and_hierarchy(self, tmp_path: Path) -> None:
        script_data = b"SLG system script content\n" * 4
        img_data = b"\x89PNG\r\n\x1a\n" + b"\x11\x22\x33\x44" * 10
        empty_data = b""

        arc_path = tmp_path / "sample.szs"
        arc_path.write_bytes(
            _build_szs(
                [
                    ("scripts/intro.txt", script_data),
                    ("cg/sub/title.png", img_data),
                    ("empty.bin", empty_data),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "SZS"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "scripts/intro.txt",
                "cg/sub/title.png",
                "empty.bin",
            ]
            assert entries[0].size == len(script_data)
            assert entries[1].size == len(img_data)
            assert entries[2].size == 0

            assert arc.read("scripts/intro.txt") == script_data
            assert arc.read("cg/sub/title.png") == img_data
            assert arc.read("empty.bin") == empty_data

    def test_cp932_entry_names(self, tmp_path: Path) -> None:
        payload = b"japanese filename payload"
        arc_path = tmp_path / "jp.szs"
        arc_path.write_bytes(_build_szs([("画像/背景_01.bmp", payload)]))

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert len(entries) == 1
            assert entries[0].name == "画像/背景_01.bmp"
            assert arc.read("画像/背景_01.bmp") == payload

    def test_create_roundtrip_and_extract(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        files_map = {
            "readme.txt": b"hello slg szs\n",
            "sub/data.bin": b"\x00\x01\x02\x03" * 32,
            "zero.dat": b"",
        }
        for rel, content in files_map.items():
            full = src_dir / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(content)

        out_arc = tmp_path / "created.szs"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            list(files_map.keys()),
            base_dir=src_dir,
            format="SZS",
        )
        assert res["format"] == "SZS"
        assert res["entries_count"] == len(files_map)

        # Verify raw bytes on disk are XOR-0x90 encoded and names use ';'
        raw = out_arc.read_bytes()
        assert raw[:8] == b"SZS100__"
        assert b"sub;data.bin" in raw[HEADER_SIZE : HEADER_SIZE + 2 * ENTRY_RECORD_SIZE]

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "SZS"
            for rel, content in files_map.items():
                assert arc.read(rel) == content

        ext_dir = tmp_path / "ext"
        backend.extract(out_arc, ext_dir)
        for rel, content in files_map.items():
            assert (ext_dir / rel).read_bytes() == content

    def test_corrupt_bounds_errors_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("SZS")
        assert fmt is not None

        # Truncated header
        short = tmp_path / "short.szs"
        short.write_bytes(b"SZS100__")
        with BinaryReader.open_file(short) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, short)

        # Invalid magic
        bad_magic = tmp_path / "bad_magic.szs"
        bad_magic.write_bytes(b"XXXX00__\x00\x00\x00\x00" + struct.pack("<i", 1) + b"\x00" * ENTRY_RECORD_SIZE)
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Blank entry name
        blank_name = tmp_path / "blank.szs"
        blank_hdr = SZS_MAGIC + SZS_VERSION_MARKER + struct.pack("<Ii", 0, 1)
        blank_idx = (b"   ").ljust(ENTRY_NAME_SIZE, b"\x00") + struct.pack(
            "<qII", HEADER_SIZE + ENTRY_RECORD_SIZE, 4, 0
        )
        blank_name.write_bytes(blank_hdr + blank_idx + _xor_bytes(b"data"))
        with BinaryReader.open_file(blank_name) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, blank_name)

        # Entry offset extends past EOF
        oob = tmp_path / "oob.szs"
        oob_hdr = SZS_MAGIC + SZS_VERSION_MARKER + struct.pack("<Ii", 0, 1)
        oob_idx = b"a.bin".ljust(ENTRY_NAME_SIZE, b"\x00") + struct.pack(
            "<qII", HEADER_SIZE + ENTRY_RECORD_SIZE, 999, 0
        )
        oob.write_bytes(oob_hdr + oob_idx + _xor_bytes(b"tiny"))
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # Negative entry offset
        neg = tmp_path / "neg.szs"
        neg_hdr = SZS_MAGIC + SZS_VERSION_MARKER + struct.pack("<Ii", 0, 1)
        neg_idx = b"a.bin".ljust(ENTRY_NAME_SIZE, b"\x00") + struct.pack("<qII", -1, 4, 0)
        neg.write_bytes(neg_hdr + neg_idx + _xor_bytes(b"data"))
        with BinaryReader.open_file(neg) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, neg)

        # Entry overlaps header/index table
        ovl = tmp_path / "ovl.szs"
        ovl_hdr = SZS_MAGIC + SZS_VERSION_MARKER + struct.pack("<Ii", 0, 1)
        ovl_idx = b"a.bin".ljust(ENTRY_NAME_SIZE, b"\x00") + struct.pack("<qII", HEADER_SIZE, 4, 0)
        ovl.write_bytes(ovl_hdr + ovl_idx + _xor_bytes(b"data"))
        with BinaryReader.open_file(ovl) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, ovl)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        entries_data = [
            ("alpha.txt", b"bridge parity payload alpha"),
            ("dir/beta.bin", b"\x00\x01\x02\x03" * 16),
        ]
        arc_path = tmp_path / "parity.szs"
        arc_path.write_bytes(_build_szs(entries_data))

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "SZS"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert be.size == ne.size
                assert bridge_arc.read(be.name) == native_data[ne.name]
